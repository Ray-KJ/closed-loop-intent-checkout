import { readyPurchase } from '../test/purchases'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { makeDraft } from '../mocks/agent'
import { expiryFromInput } from '../lib/authorization'
import { expiryDate } from '../lib/format'
import { canonicalHash, signedMandate } from '../lib/canonical'

let api, request
const brief = () => ({ ...makeDraft(), raw_request: 'Navy cotton joggers',
  hard: { category: 'Trousers', color: ['Dark Blue'], size: 'M', qty: 1, max_price: 6000 },
  soft: [{ id: 's1', text: 'cotton' }], seller_allowlist: ['sel_03', 'sel_01'] })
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

test('creates a DRAFT with sorted permissions, date-only deadline and user log without moving funds', async () => {
  vi.spyOn(Date, 'now').mockReturnValue(Date.parse('2026-10-14T00:00:00Z'))
  const value = { ...brief(), expires_at: expiryFromInput('2026-10-20') }
  await api.saveAgentDraft(value, [])
  const mandate = await api.createAuthorization(readyPurchase(value))
  expect(mandate.status).toBe('DRAFT')
  expect(mandate.seller_allowlist).toEqual(['sel_01', 'sel_03'])
  expect(mandate.expires_at).toBe('2026-10-20T16:00:00Z')
  expect(expiryDate(mandate.expires_at)).toBe('20 Oct 2026')
  expect(mandate.log[0]).toMatchObject({ from: null, to: 'DRAFT', actor: 'user' })
  expect(await request((state) => ({ draft: state.agentDraft, orders: state.orders.length, ledger: state.ledger.length }))).toEqual({ draft: null, orders: 0, ledger: 2 })
})

test('draft edits update only allowed fields and reject invalid permissions without partial writes', async () => {
  const mandate = await api.createAuthorization(readyPurchase(brief()))
  const hard = { ...mandate.hard, qty: 2 }
  expect((await api.updateAuthorization(mandate.intent_id, { hard })).hard.qty).toBe(2)
  await expect(api.updateAuthorization(mandate.intent_id, { mode: 'confirm' })).rejects.toThrow('Only requirements')
  await expect(api.updateAuthorization(mandate.intent_id, { hard: { ...hard, qty: 3 }, seller_allowlist: ['missing'] })).rejects.toThrow('Store not found')
  expect((await api.getAuthorization(mandate.intent_id)).hard.qty).toBe(2)
})

test('confirmation freezes the exact payload; signing needs a passkey and is repeat-safe', async () => {
  const mandate = await api.createAuthorization(readyPurchase(brief()))
  const { challenge, mandate: registered } = await api.registerAuthorization(mandate.intent_id)
  expect(registered.status).toBe('REGISTERED')
  expect(challenge).toBe(await canonicalHash(signedMandate(registered)))
  await expect(api.updateAuthorization(mandate.intent_id, { hard: { ...mandate.hard, qty: 2 } })).rejects.toThrow('stage')
  await expect(api.approveAuthorization(mandate.intent_id)).rejects.toThrow('passkey')
  await api.createPasskey()
  const approved = await api.approveAuthorization(mandate.intent_id)
  expect(approved.status).toBe('APPROVED')
  expect(approved.signed_hash).toBe(challenge)
  expect(approved.signature.credential_id).toBe('demo_usr_01')
  expect((await api.approveAuthorization(mandate.intent_id)).log).toEqual(approved.log)
  await expect(api.updateAuthorization(mandate.intent_id, { expires_at: expiryFromInput('2099-02-01') })).rejects.toThrow('stage')
  expect(await request((state) => state.ledger.length)).toBe(2)
})

test('signing rejects a changed confirmed payload', async () => {
  const mandate = await api.createAuthorization(readyPurchase(brief()))
  await api.registerAuthorization(mandate.intent_id)
  await api.createPasskey()
  await request((state) => { state.authorizations[0].hard.qty = 2 })
  await expect(api.approveAuthorization(mandate.intent_id)).rejects.toThrow('confirmed brief changed')
  expect((await api.getAuthorization(mandate.intent_id)).signature).toBeNull()
})

test('authorizations are isolated between identities for reads and all mutations', async () => {
  const mandate = await api.createAuthorization(readyPurchase(brief()))
  await api.signIn({ user_id: 'usr_02' })
  expect(await api.getAuthorizations()).toEqual([])
  for (const action of [() => api.getAuthorization(mandate.intent_id), () => api.updateAuthorization(mandate.intent_id, {}), () => api.registerAuthorization(mandate.intent_id), () => api.revokeAuthorization(mandate.intent_id)]) {
    await expect(action()).rejects.toThrow('not found')
  }
})

test('the exact expiry instant persists EXPIRED once, even when the requested action fails', async () => {
  const mandate = await api.createAuthorization(readyPurchase(brief()))
  vi.spyOn(Date, 'now').mockReturnValue(Date.parse(mandate.expires_at))
  await expect(api.registerAuthorization(mandate.intent_id)).rejects.toThrow('expired')
  const expired = await api.getAuthorization(mandate.intent_id)
  expect(expired.status).toBe('EXPIRED')
  expect(expired.log.at(-1)).toMatchObject({ actor: 'platform_ops', to: 'EXPIRED' })
  expect((await api.revokeAuthorization(mandate.intent_id)).log).toEqual(expired.log)
  expect(JSON.parse(localStorage.getItem('relay.demo.v2')).authorizations[0].status).toBe('EXPIRED')
})

test('revocation before payment terminates permission and leaves funds unchanged', async () => {
  const mandate = await api.createAuthorization(readyPurchase(brief()))
  expect((await api.getAuthorization(mandate.intent_id)).can_revoke).toBe(true)
  expect((await api.revokeAuthorization(mandate.intent_id)).status).toBe('REVOKED')
  expect((await api.getAuthorization(mandate.intent_id)).can_revoke).toBe(false)
  await expect(api.registerAuthorization(mandate.intent_id)).rejects.toThrow('stage')
  expect(await request((state) => state.ledger.length)).toBe(2)
})

test('invalid draft cannot create an authorization', async () => {
  await expect(api.createAuthorization(readyPurchase({ ...brief(), seller_allowlist: [] }))).rejects.toThrow('valid stores')
  await expect(api.createAuthorization(readyPurchase({ ...brief(), expires_at: '2000-01-01T00:00:00Z' }))).rejects.toThrow('future')
  expect(await api.getAuthorizations()).toEqual([])
})
