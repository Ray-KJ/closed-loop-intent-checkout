import { readyPurchase } from '../test/purchases'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { parseRequirements } from './requirements'
import { makeDraft } from '../mocks/agent'
import { expiryDateBounds, expiryFromInput, validateExpiry } from '../lib/authorization'

let api
const snapshot = () => localStorage.getItem('relay.demo.v2')
beforeEach(async () => {
  vi.resetModules()
  const storage = new Map()
  vi.stubGlobal('localStorage', { getItem: (key) => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value) })
  api = await import('./index')
})
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals() })

test('multiple colors are alternatives, canonicalized on write, and the chosen variant is checked', async () => {
  await api.createPasskey()
  const { draft } = await api.getAgentSetup('prd_0108775', 'var_0108775001_M')
  const mandate = await api.createAuthorization(readyPurchase({ ...draft, hard: { ...draft.hard, color: ['Dark Blue', 'Black', 'Black'] } }))
  expect(mandate.hard.color).toEqual(['Black', 'Dark Blue'])
  await api.registerAuthorization(mandate.intent_id)
  await api.approveAuthorization(mandate.intent_id)
  const result = await api.runAuthorization(mandate.intent_id)
  expect(result.latest_cart.items).toHaveLength(1)
  expect(result.latest_cart.items[0].variant_id).toBe('var_0108775001_M')
  expect(result.verdict.constraints.find((check) => check.constraint === 'hard.color')).toMatchObject({ result: 'pass', evidence: { value: 'Black' } })
  expect(result.run_events.filter((event) => event.proposal.kind === 'search').map((event) => event.proposal.filters.color)).toEqual(['Black', 'Dark Blue'])
})

test('parser expands dark colors and recognizes an explicit alternative', () => {
  expect(parseRequirements('dark colors', makeDraft()).hard.color).toEqual(['Black', 'Dark Blue'])
  expect(parseRequirements('navy or black', makeDraft()).hard.color).toEqual(['Black', 'Dark Blue'])
})

test('empty or unknown color sets cannot overwrite a saved brief', async () => {
  const { draft } = await api.getAgentSetup('prd_0108775')
  const mandate = await api.createAuthorization(readyPurchase(draft))
  const before = snapshot()
  for (const color of [[], ['Unknown']]) await expect(api.updateAuthorization(mandate.intent_id, { hard: { ...draft.hard, color } })).rejects.toThrow()
  expect(snapshot()).toBe(before)
})

test('reading an expired mandate returns a flag without changing stored status, log, orders or funds', async () => {
  const { draft } = await api.getAgentSetup('prd_0108775')
  const mandate = await api.createAuthorization(readyPurchase(draft))
  vi.spyOn(Date, 'now').mockReturnValue(Date.parse(mandate.expires_at))
  const before = snapshot()
  expect(await api.getAuthorization(mandate.intent_id)).toMatchObject({ status: 'DRAFT', expired: true })
  const [listed] = await api.getAuthorizations()
  expect(listed).toMatchObject({ status: 'DRAFT', expired: true })
  for (const field of ['latest_cart', 'verdict', 'log', 'run_events']) expect(listed).not.toHaveProperty(field)
  expect(snapshot()).toBe(before)
  expect(await api.revokeAuthorization(mandate.intent_id)).toMatchObject({ status: 'EXPIRED', expired: false })
  expect(JSON.parse(snapshot()).authorizations[0].log.at(-1)).toMatchObject({ actor: 'platform_ops', to: 'EXPIRED' })
})

test('expiry validates exact inclusive 1h/30d boundaries and date-only bounds near midnight', () => {
  const now = Date.parse('2026-10-14T15:30:00Z')
  for (const difference of [3600000, 30 * 86400000]) expect(() => validateExpiry(new Date(now + difference).toISOString().replace('.000Z', 'Z'), now)).not.toThrow()
  expect(() => validateExpiry(new Date(now + 3599000).toISOString().replace('.000Z', 'Z'), now)).toThrow('expires_too_soon')
  expect(() => validateExpiry(new Date(now + 30 * 86400000 + 1000).toISOString().replace('.000Z', 'Z'), now)).toThrow('expires_too_late')
  const bounds = expiryDateBounds(now)
  expect(bounds).toEqual({ min: '2026-10-15', max: '2026-11-12' })
  expect(() => validateExpiry(expiryFromInput(bounds.min), now)).not.toThrow()
  expect(() => validateExpiry(expiryFromInput(bounds.max), now)).not.toThrow()
})

test('registration rechecks a draft that now has less than an hour remaining', async () => {
  const { draft } = await api.getAgentSetup('prd_0108775')
  const mandate = await api.createAuthorization(readyPurchase(draft))
  vi.spyOn(Date, 'now').mockReturnValue(Date.parse(mandate.expires_at) - 1800000)
  const before = snapshot()
  await expect(api.registerAuthorization(mandate.intent_id)).rejects.toThrow('expires_too_soon')
  expect(snapshot()).toBe(before)
})
