import { readyPurchase } from '../test/purchases'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { canonicalHash } from '../lib/canonical'
import { checkIntent } from './requirements'

let api, request
const snapshot = () => JSON.parse(localStorage.getItem('relay.demo.v2'))
const wallet = () => snapshot().ledger.filter((entry) => entry.account === 'wallet:usr_01').reduce((sum, entry) => sum + entry.amount, 0)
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

async function authorize({ mode = 'autonomous', product = 'prd_0108775', variant = 'var_0108775015_M', changes = {} } = {}) {
  await api.createPasskey()
  const { draft } = await api.getAgentSetup(product, variant)
  const mandate = await api.createAuthorization(readyPurchase({ ...draft, mode, ...changes }))
  await api.registerAuthorization(mandate.intent_id)
  return api.approveAuthorization(mandate.intent_id)
}

test('autonomous pass records search/pick, checks exact quotes and atomically holds funds', async () => {
  const mandate = await authorize()
  const result = await api.runAuthorization(mandate.intent_id)
  expect(result.status).toBe('FULFILLING')
  expect(result.run_events.map((event) => event.proposal.kind)).toEqual(['search', 'pick'])
  expect(result.run_events.every((event) => event.actor === 'agent')).toBe(true)
  expect(result.latest_cart.items[0].variant_id).toBe('var_0108775015_M')
  expect(result.verdict.overall).toBe('pass')
  expect(result.verdict.cart_hash).toBe(await canonicalHash(result.latest_cart))
  for (const check of result.verdict.constraints.filter((item) => item.actor === 'llm_judge')) {
    expect(result.product_snapshot[check.evidence.source_field]).toContain(check.evidence.quote)
  }
  expect(wallet()).toBe(15001)
  expect(snapshot().orders[0]).toMatchObject({ escrow: 'HELD', amount: 4999 })
  expect(snapshot().products[0].variants.find((item) => item.variant_id === 'var_0108775015_M').stock).toBe(9)
  expect(snapshot().ledger.reduce((sum, entry) => sum + entry.amount, 0)).toBe(0)
  await expect(api.runAuthorization(mandate.intent_id)).rejects.toThrow('stage')
  expect(snapshot().orders).toHaveLength(1)
})

test.each(['fail', 'exception'])('autonomous %s blocks checkout without changing funds or stock', async (expected) => {
  const options = expected === 'fail'
    ? { product: 'prd_9000012', variant: 'var_9000012015_M', changes: { soft: [{ id: 's1', text: 'relaxed fit' }] } }
    : { changes: { soft: [{ id: 's1', text: 'machine washable' }] } }
  const mandate = await authorize(options)
  const before = snapshot().products
  const result = await api.runAuthorization(mandate.intent_id)
  expect(result.status).toBe('APPROVED')
  expect(result.verdict.overall).toBe(expected)
  expect(result.checkout_hash).toBeNull()
  expect(wallet()).toBe(20000)
  expect(snapshot().orders).toEqual([])
  expect(snapshot().products).toEqual(before)
})

test('confirmation waits for an explicit exact-cart approval and retries do not charge twice', async () => {
  const mandate = await authorize({ mode: 'confirm', changes: { soft: [{ id: 's1', text: 'machine washable' }] } })
  const proposed = await api.runAuthorization(mandate.intent_id)
  expect(proposed.verdict.overall).toBe('exception')
  expect(wallet()).toBe(20000)
  const purchased = await api.approveCart(mandate.intent_id, { idempotencyKey: 'approve-once' })
  expect(purchased.status).toBe('FULFILLING')
  expect(purchased.approval_record).toMatchObject({ intent_id: mandate.intent_id, cart_hash: await canonicalHash(proposed.latest_cart), credential_id: 'demo_usr_01' })
  const before = snapshot()
  expect((await api.approveCart(mandate.intent_id, { idempotencyKey: 'approve-once' })).order_id).toBe(purchased.order_id)
  expect(snapshot().ledger).toEqual(before.ledger)
  expect(snapshot().orders).toHaveLength(1)
})

test('changed cart or verdict identity cannot be approved', async () => {
  const mandate = await authorize({ mode: 'confirm' })
  await api.runAuthorization(mandate.intent_id)
  await request((state) => { state.authorizations[0].latest_cart.items[0].qty = 2 })
  await expect(api.approveCart(mandate.intent_id)).rejects.toThrow('cart changed')
  await api.runAuthorization(mandate.intent_id)
  await request((state) => { state.authorizations[0].verdict.intent_id = 'int_other' })
  await expect(api.approveCart(mandate.intent_id)).rejects.toThrow('cart changed')
  expect(wallet()).toBe(20000)
  expect(snapshot().authorizations[0].approval_record).toBeNull()
})

test.each(['price', 'stock', 'description'])('changed %s blocks confirmation checkout without partial writes', async (field) => {
  const mandate = await authorize({ mode: 'confirm' })
  await api.runAuthorization(mandate.intent_id)
  await request((state) => {
    const product = state.products[0]
    const variant = product.variants.find((item) => item.variant_id === 'var_0108775015_M')
    if (field === 'price') variant.price++
    else if (field === 'stock') variant.stock = 0
    else product.detail_desc = 'Slim fit in linen.'
  })
  const before = snapshot()
  await expect(api.approveCart(mandate.intent_id)).rejects.toThrow(field === 'description' ? 'Product details changed' : 'Price or stock changed')
  expect(snapshot()).toEqual(before)
})

test('seller permissions constrain search and cannot be bypassed by confirmation', async () => {
  const mandate = await authorize({ mode: 'confirm', changes: { seller_allowlist: ['sel_01'] } })
  const proposed = await api.runAuthorization(mandate.intent_id)
  expect(proposed.latest_cart.seller_id).toBe('sel_01')
  expect(proposed.run_events[0].results.every((item) => item.seller_id === 'sel_01')).toBe(true)
  await request(async (state) => {
    const current = state.authorizations[0]
    current.latest_cart.seller_id = 'sel_03'
    current.verdict.cart_hash = await canonicalHash(current.latest_cart)
  })
  await expect(api.approveCart(mandate.intent_id)).rejects.toThrow('store is not allowed')
  expect(wallet()).toBe(20000)
})

test('quantity uses total budget for search and selected variant survives the agent pick', async () => {
  const { draft } = await api.getAgentSetup('prd_0108775', 'var_0108775015_S')
  const mandate = await authorize({ variant: 'var_0108775015_S', changes: { hard: { ...draft.hard, qty: 2, max_price: 10000 } } })
  const result = await api.runAuthorization(mandate.intent_id)
  expect(result.run_events[0].proposal.filters.max_price).toBe(5000)
  expect(result.latest_cart.items[0]).toMatchObject({ variant_id: 'var_0108775015_S', qty: 2 })
  expect(result.latest_cart.total).toBe(9998)
  expect(wallet()).toBe(10002)
})

test('empty search records one step and moves no funds', async () => {
  const { draft } = await api.getAgentSetup('prd_0108775', 'var_0108775015_M')
  const mandate = await authorize({ changes: { hard: { ...draft.hard, size: 'XL' } } })
  const result = await api.runAuthorization(mandate.intent_id)
  expect(result.run_events).toHaveLength(1)
  expect(result.latest_cart).toBeNull()
  expect(result.run_note).toContain('No in-stock product')
  expect(wallet()).toBe(20000)
})

test('insufficient funds rolls back checkout, cart and stock together', async () => {
  const { draft } = await api.getAgentSetup('prd_0108775', 'var_0108775015_M')
  const mandate = await authorize({ changes: { hard: { ...draft.hard, qty: 5, max_price: 30000 } } })
  const before = snapshot()
  await expect(api.runAuthorization(mandate.intent_id)).rejects.toThrow('Insufficient wallet balance')
  expect(snapshot()).toEqual(before)
})

test('expiry or modified signed content prevents checkout', async () => {
  const mandate = await authorize({ mode: 'confirm' })
  await api.runAuthorization(mandate.intent_id)
  await request((state) => { state.authorizations[0].hard.qty = 2 })
  await expect(api.approveCart(mandate.intent_id)).rejects.toThrow('Signed authorization content changed')
  vi.spyOn(Date, 'now').mockReturnValue(Date.parse(mandate.expires_at))
  await expect(api.approveCart(mandate.intent_id)).rejects.toThrow('expired')
  expect(wallet()).toBe(20000)
})

test('unshipped purchase revoke refunds once and restores stock', async () => {
  const mandate = await authorize()
  const result = await api.runAuthorization(mandate.intent_id)
  expect((await api.getAuthorization(mandate.intent_id)).can_revoke).toBe(true)
  expect((await api.revokeAuthorization(mandate.intent_id)).status).toBe('REVOKED')
  expect(wallet()).toBe(20000)
  expect(snapshot().orders.find((item) => item.order_id === result.order_id).escrow).toBe('REFUNDED')
  expect(snapshot().products[0].variants.find((item) => item.variant_id === 'var_0108775015_M').stock).toBe(10)
  await expect(api.revokeAuthorization(mandate.intent_id)).rejects.toThrow('already finished')
})

test('cross-account approval is rejected', async () => {
  const mandate = await authorize({ mode: 'confirm' })
  await api.runAuthorization(mandate.intent_id)
  await api.signIn({ user_id: 'usr_02' })
  await api.createPasskey()
  await expect(api.approveCart(mandate.intent_id)).rejects.toThrow('not found')
  expect(snapshot().orders).toEqual([])
})

test('paid orders do not expire, and shipment blocks revocation without refunding funds', async () => {
  const mandate = await authorize()
  const purchased = await api.runAuthorization(mandate.intent_id)
  vi.spyOn(Date, 'now').mockReturnValue(Date.parse(mandate.expires_at))
  expect((await api.getAuthorization(mandate.intent_id)).status).toBe('FULFILLING')
  await request((state) => { state.orders.find((item) => item.order_id === purchased.order_id).shipped_at = mandate.expires_at })
  expect((await api.getAuthorization(mandate.intent_id)).can_revoke).toBe(false)
  const before = snapshot()
  await expect(api.revokeAuthorization(mandate.intent_id)).rejects.toThrow('shipped')
  expect(snapshot()).toEqual(before)
})

test('fixture judge returns exact quotes, ambiguous blend exceptions and overall fail precedence', () => {
  const mandate = { intent_id: 'int_test', hard: { category: 'Trousers', color: 'Dark Blue', size: 'M', qty: 1, max_price: 6000 }, seller_allowlist: null, soft: [{ id: 's1', text: 'cotton' }, { id: 's2', text: 'relaxed fit' }, { id: 's3', text: 'waterproof' }] }
  const product = { category: 'Trousers', detail_desc: 'Cotton blend. Slim fit.' }
  const variant = { color: 'Dark Blue', size: 'M', price: 4999, stock: 10 }
  const verdict = checkIntent(mandate, product, variant, 'hash')
  expect(verdict.overall).toBe('fail')
  expect(verdict.constraints.filter((item) => item.actor === 'llm_judge').map((item) => item.result)).toEqual(['exception', 'fail', 'exception'])
  expect(verdict.constraints.find((item) => item.constraint === 'soft.s2').evidence.quote).toBe('Slim fit')
})

test('per-item caps stay signed independently and cannot be loosened after authorization', async () => {
  const mandate = await authorize({ mode: 'confirm', changes: { unit_max_price: 6000 } })
  await api.runAuthorization(mandate.intent_id)
  await request((state) => { state.authorizations[0].unit_max_price = 7000 })
  await expect(api.approveCart(mandate.intent_id)).rejects.toThrow('Signed authorization content changed')
  expect(wallet()).toBe(20000)
})
