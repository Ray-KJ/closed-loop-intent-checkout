import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { parseRequirements, validateRequirements } from './requirements'
import { defaultExpiry, expiryFromInput, expiryInputValue, singaporeDate, validateExpiry } from '../lib/authorization'
import { normalizeBrief } from '../lib/brief'
import { makeDraft } from '../mocks/agent'

let api, request
const messages = [{ role: 'user', text: 'Navy joggers' }]
const draft = () => ({ ...makeDraft(), raw_request: 'Navy joggers' })
beforeEach(async () => {
  vi.resetModules()
  const storage = new Map()
  vi.stubGlobal('localStorage', {
    getItem: (key) => storage.get(key) ?? null,
    setItem: (key, value) => storage.set(key, value),
  })
  api = await import('./index')
  ;({ request } = await import('./store'))
})
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals() })

test('parser separates structured limits from material and fit requirements', () => {
  const parsed = parseRequirements('navy cotton joggers, size M, under SGD 60, relaxed fit', draft())
  expect(parsed.hard).toEqual({ category: 'Trousers', color: ['Dark Blue'], size: 'M', max_price: 6000, qty: null })
  expect(parsed.soft.map((item) => item.text)).toEqual(['cotton', 'relaxed fit'])
})

test('follow-up preserves existing permissions and updates known soft requirements', () => {
  const original = { ...draft(), hard: { category: 'Trousers', color: ['Dark Blue'], size: 'M', max_price: 6000, qty: 2 }, soft: [{ id: 's1', text: 'cotton' }, { id: 's2', text: 'relaxed fit' }] }
  const result = parseRequirements('black linen slim fit', original)
  expect(result.hard).toEqual({ ...original.hard, color: ['Black'] })
  expect(result.soft.map((item) => item.text)).toEqual(['linen', 'slim fit'])
  expect(original.soft[0].text).toBe('cotton')
})

test.each(['not cotton', 'waterproof joggers', 'for a wedding'])('unknown or negative wording is retained for review: %s', (message) => {
  expect(parseRequirements(message, draft()).soft.some((item) => item.text === message)).toBe(true)
})

test('date picker includes the selected Singapore day and round-trips at next midnight', () => {
  expect(expiryFromInput('2026-11-01')).toBe('2026-11-01T16:00:00Z')
  expect(expiryInputValue('2026-11-01T16:00:00Z')).toBe('2026-11-01')
  expect(expiryInputValue('2026-11-01T10:30:00Z')).toBe('2026-11-01')
  expect(expiryFromInput('2026-12-31')).toBe('2026-12-31T16:00:00Z')
  expect(expiryInputValue(expiryFromInput('2026-12-31'))).toBe('2026-12-31')
  expect(expiryFromInput('2026-02-30')).toBeNull()
  expect(expiryFromInput('2026-11-01T18:30')).toBeNull()
  expect(expiryFromInput('')).toBeNull()
})

test('today needs at least one hour remaining and the default selects tomorrow', () => {
  vi.spyOn(Date, 'now').mockReturnValue(Date.parse('2026-10-13T15:59:59Z'))
  expect(singaporeDate()).toBe('2026-10-13')
  expect(() => validateExpiry(expiryFromInput('2026-10-13'))).toThrow('expires_too_soon')
  expect(expiryInputValue(defaultExpiry())).toBe('2026-10-14')
  vi.spyOn(Date, 'now').mockReturnValue(Date.parse('2026-10-13T16:00:00Z'))
  expect(singaporeDate()).toBe('2026-10-14')
  expect(() => validateExpiry(expiryFromInput('2026-10-13'))).toThrow('future')
})

test('expiry rejects the exact current instant, past dates and noncanonical UTC strings', () => {
  vi.spyOn(Date, 'now').mockReturnValue(Date.parse('2026-10-13T00:00:00Z'))
  for (const value of ['2026-10-13T00:00:00Z', '2026-10-12T00:00:00Z', '2026-10-14T00:00:00.000Z', '2026-10-14T08:00:00+08:00']) {
    expect(() => validateExpiry(value)).toThrow('future')
  }
  expect(() => validateExpiry('2026-11-01T00:00:00Z')).not.toThrow()
})

test.each([
  ['quantity', (value) => { value.hard.qty = 1.5 }],
  ['budget', (value) => { value.hard.max_price = 100.5 }],
  ['empty allowlist', (value) => { value.seller_allowlist = [] }],
  ['duplicate allowlist', (value) => { value.seller_allowlist = ['sel_01', 'sel_01'] }],
  ['duplicate soft IDs', (value) => { value.soft = [{ id: 's1', text: 'cotton' }, { id: 's1', text: 'relaxed fit' }] }],
])('validates %s before saving', (_label, change) => {
  const value = draft()
  change(value)
  expect(() => validateRequirements(value)).toThrow()
})

test('selected variant initializes matching requirements and store display name', async () => {
  const setup = await api.getAgentSetup('prd_0108775', 'var_0108775015_S')
  expect(setup.draft.hard).toEqual({ category: 'Trousers', color: ['Dark Blue'], size: 'S', max_price: null, qty: null })
  expect(setup.draft.referenceVariantId).toBe('var_0108775015_S')
  expect(setup.product.seller_name).toBe('Relay Clothing')
  await expect(api.getAgentSetup('prd_0108775', 'var_0401001015_M')).rejects.toThrow('Variant not found')
  await expect(api.getAgentSetup('prd_0301003')).rejects.toThrow('out of stock')
})

test('saves and reloads editable requirements, permission controls and conversation without creating a mandate', async () => {
  const saved = { ...draft(), seller_allowlist: ['sel_01'], mode: 'confirm' }
  expect(await api.saveAgentDraft(saved, messages)).toBe(true)
  vi.resetModules()
  api = await import('./index')
  const setup = await api.getAgentSetup()
  expect(setup.draft).toEqual(normalizeBrief(saved))
  expect(setup.messages).toEqual(messages)
  const state = JSON.parse(localStorage.getItem('relay.demo.v2'))
  expect(state.authorizations).toEqual([])
  expect(state.orders).toEqual([])
  expect(state.ledger).toHaveLength(2)
})

test('invalid store or expired permission cannot overwrite a saved brief', async () => {
  const saved = draft()
  await api.saveAgentDraft(saved, messages)
  await expect(api.saveAgentDraft({ ...saved, seller_allowlist: ['missing'] }, messages)).rejects.toThrow('Store not found')
  await expect(api.saveAgentDraft({ ...saved, expires_at: '2000-01-01T00:00:00Z' }, messages)).rejects.toThrow('future')
  expect((await api.getAgentSetup()).draft).toEqual(normalizeBrief(saved))
})

test('saved brief belongs to its identity and starting variant', async () => {
  const setup = await api.getAgentSetup('prd_0108775', 'var_0108775015_S')
  await api.saveAgentDraft({ ...setup.draft, hard: { ...setup.draft.hard, qty: 3 } }, messages)
  expect((await api.getAgentSetup('prd_0108775', 'var_0108775015_M')).draft.hard.qty).toBeNull()
  await api.signIn({ user_id: 'usr_02' })
  expect((await api.getAgentSetup('prd_0108775', 'var_0108775015_S')).messages).toBeUndefined()
  await api.signOut()
  expect((await api.getAgentSetup()).messages).toBeUndefined()
  await expect(api.saveAgentDraft(draft(), messages)).rejects.toThrow('Sign in')
})

test('rejects a variant outside its reference product before persisting', async () => {
  await expect(api.saveAgentDraft({ ...draft(), referenceProductId: 'prd_0108775', referenceVariantId: 'var_0401001015_M' }, messages)).rejects.toThrow('Variant not found')
  expect(await request((state) => state.agentDraft)).toBeNull()
})

test('an unfinished color selection can be saved without becoming any-color permission', async () => {
  const { updateBrief } = await import('../lib/brief')
  const partial = updateBrief(makeDraft(), 'color', [])
  await api.saveAgentDraft(partial, [])
  const restored = (await api.getAgentSetup()).draft
  expect(restored.hard.color).toEqual([])
  expect(restored.collection.confirmed_fields).not.toContain('slot1.hard.color')
})
