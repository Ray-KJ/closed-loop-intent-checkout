import { readyPurchase } from '../test/purchases'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { canonicalHash, signedMandate } from '../lib/canonical'

let api, request, storage
beforeEach(async () => {
  vi.resetModules()
  storage = new Map()
  vi.stubGlobal('localStorage', { getItem: (key) => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value) })
  api = await import('./index')
  ;({ request } = await import('./store'))
})
afterEach(() => vi.unstubAllGlobals())

test('five ordinary records cover five scenarios, with consistent orders and signed price watches', async () => {
  await api.prepareAuthorizationSamples()
  const records = await api.getAuthorizations()
  expect(records).toHaveLength(5)
  expect(records.filter((item) => item.watching)).toHaveLength(1)
  expect(records.map((item) => item.expired ? 'EXPIRED' : item.status).sort()).toEqual(['APPROVED', 'COMPLETED', 'EXPIRED', 'FAILED', 'REVOKED'])
  const orders = await api.getOrders()
  expect(orders).toHaveLength(2)
  expect(orders.find((item) => item.status === 'COMPLETED').escrow).toBe('RELEASED')
  expect(orders.find((item) => item.status === 'FAILED').escrow).toBe('REFUNDED')
  expect((await api.getWallet()).escrow_held).toBe(0)
  const stored = JSON.parse(storage.get('relay.demo.v2'))
  expect(stored.ledger.reduce((sum, entry) => sum + entry.amount, 0)).toBe(0)
  for (const record of records.filter((item) => item.watching)) {
    expect(record.signed_hash).toBe(await canonicalHash(signedMandate(record)))
    const detail = await api.getAuthorization(record.intent_id)
    expect(detail.latest_run.outcome).toBe('no_match')
    await api.setDemoPrice(stored.variantPreferences[record.intent_id], record.hard.max_price)
    expect((await api.getAuthorization(record.intent_id)).status).toBe('FULFILLING')
  }
})

test('preparing samples again is idempotent, reuses history and archives duplicates without deleting them', async () => {
  await request((state) => { state.authorizations.push({ intent_id: 'old_revoked_1', user_id: state.user.user_id, status: 'REVOKED', created_at: '2026-01-01T00:00:00Z', hard: { category: 'Trousers', max_price: 6000, qty: 1 }, expires_at: '2026-01-01T00:00:00Z' }, { intent_id: 'old_revoked_2', user_id: state.user.user_id, status: 'REVOKED', created_at: '2026-01-01T00:00:00Z', hard: { category: 'Trousers', max_price: 6000, qty: 1 }, expires_at: '2026-01-01T00:00:00Z' }) })
  await api.prepareAuthorizationSamples()
  const before = storage.get('relay.demo.v2')
  await api.prepareAuthorizationSamples()
  expect(storage.get('relay.demo.v2')).toBe(before)
  expect(await api.getAuthorizations()).toHaveLength(5)
  const records = JSON.parse(before).authorizations
  expect(records.some((item) => item.intent_id === 'old_revoked_1' && !item.archived)).toBe(true)
  expect(records.some((item) => item.intent_id === 'old_revoked_2' && item.archived)).toBe(true)
  expect((await api.getAuthorization('old_revoked_2')).status).toBe('REVOKED')
})

test('sample setup does not hide active permissions or another user’s records', async () => {
  const { draft } = await api.getAgentSetup('prd_0108775', 'var_0108775015_M')
  const own = await api.createAuthorization(readyPurchase(draft))
  await expect(api.prepareAuthorizationSamples()).rejects.toThrow('active authorizations')
  await api.signIn({ user_id: 'usr_02' })
  await api.prepareAuthorizationSamples()
  expect(await api.getAuthorizations()).toHaveLength(5)
  await api.signIn({ user_id: 'usr_01' })
  expect((await api.getAuthorizations()).map((item) => item.intent_id)).toEqual([own.intent_id])
})


test('upgrading the old six-record set stops the duplicate watcher without changing signed terms', async () => {
  await api.prepareAuthorizationSamples()
  const watch = (await api.getAuthorizations()).find((item) => item.watching)
  await request((state) => {
    state.authorizations.push({ ...structuredClone(state.authorizations.find((item) => item.intent_id === watch.intent_id)), intent_id: 'legacy_duplicate' })
    state.authorization_samples[state.user.user_id].push('legacy_duplicate')
  })
  await api.prepareAuthorizationSamples()
  expect(await api.getAuthorizations()).toHaveLength(5)
  const archived = await api.getAuthorization('legacy_duplicate')
  expect(archived).toMatchObject({ status: 'REVOKED', archived: true, watching: false })
  expect((await api.getAuthorization(watch.intent_id)).signed_hash).toBe(watch.signed_hash)
  expect((await api.getAuthorizations()).filter((item) => item.watching)).toHaveLength(1)
})
