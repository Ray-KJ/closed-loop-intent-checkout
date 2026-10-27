import { readyPurchase } from '../test/purchases'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

let api, request
const snapshot = () => JSON.parse(localStorage.getItem('relay.demo.v2'))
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

async function purchase({ flagged = false } = {}) {
  await api.createPasskey()
  const { draft } = await api.getAgentSetup('prd_0108775', 'var_0108775015_M')
  const mandate = await api.createAuthorization(readyPurchase({ ...draft, mode: flagged ? 'confirm' : 'autonomous',
    soft: flagged ? [{ id: 's1', text: 'machine washable' }] : draft.soft }))
  await api.registerAuthorization(mandate.intent_id)
  await api.approveAuthorization(mandate.intent_id)
  const result = await api.runAuthorization(mandate.intent_id)
  return flagged ? api.approveCart(mandate.intent_id, { idempotencyKey: 'flagged-approval' }) : result
}

test('wallet shows available balance, held escrow and latest-first identity-specific entries', async () => {
  const mandate = await purchase()
  const wallet = await api.getWallet()
  expect(wallet).toMatchObject({ balance: 15001, escrow: 4999, currency: 'SGD' })
  expect(wallet.entries[0].amount).toBe(-4999)
  expect(wallet.entries.every((entry) => entry.account === 'wallet:usr_01')).toBe(true)
  expect((await api.getOrders())[0].order_id).toBe(mandate.order_id)
  expect((await api.getOrder(mandate.order_id)).product.seller_name).toBe('Relay Clothing')
})

test('demo top-up is duplicate-safe and rejects reusing its key for another amount', async () => {
  expect(await api.addDemoFunds(5000, 'topup-once')).toEqual({ balance: 25000 })
  const before = snapshot()
  expect(await api.addDemoFunds(5000, 'topup-once')).toEqual({ balance: 25000 })
  expect(snapshot().ledger).toEqual(before.ledger)
  await expect(api.addDemoFunds(6000, 'topup-once')).rejects.toThrow('different transfer')
  expect(snapshot().ledger.reduce((sum, entry) => sum + entry.amount, 0)).toBe(0)
})

test.each([0, -100, 1.5, Number.MAX_SAFE_INTEGER + 1, Number.MAX_SAFE_INTEGER])('invalid or overflowing top-up leaves the ledger unchanged: %s', async (amount) => {
  await api.getWallet()
  const before = snapshot()
  await expect(api.addDemoFunds(amount)).rejects.toThrow()
  expect(snapshot()).toEqual(before)
})

test('shipment is required, matching delivery releases escrow once and keeps the wallet debit', async () => {
  const mandate = await purchase()
  await expect(api.markDelivered(mandate.order_id, { matches: true })).rejects.toThrow('Ship')
  expect((await api.markShipped(mandate.order_id)).shipped_at).toBeTruthy()
  await expect(api.markShipped(mandate.order_id)).rejects.toThrow('again')
  await expect(api.revokeAuthorization(mandate.intent_id)).rejects.toThrow('shipped')
  const completed = await api.markDelivered(mandate.order_id, { matches: true })
  expect(completed).toMatchObject({ status: 'COMPLETED', escrow: 'RELEASED' })
  expect(await api.getWallet()).toMatchObject({ balance: 15001, escrow: 0 })
  expect(snapshot().ledger.filter((entry) => entry.account === 'seller:sel_03').reduce((sum, entry) => sum + entry.amount, 0)).toBe(4999)
  const before = snapshot()
  await expect(api.markDelivered(mandate.order_id, { matches: false })).rejects.toThrow('stage')
  expect(snapshot()).toEqual(before)
})

test('matching delivery of an explicitly flagged cart completes with exceptions', async () => {
  const mandate = await purchase({ flagged: true })
  await api.markShipped(mandate.order_id)
  expect(await api.markDelivered(mandate.order_id, { matches: true })).toMatchObject({ status: 'COMPLETED_WITH_EXCEPTIONS', escrow: 'RELEASED' })
})

test('mismatching delivery refunds the wallet and never auto-releases after waiting', async () => {
  const mandate = await purchase()
  await api.markShipped(mandate.order_id)
  vi.spyOn(Date, 'now').mockReturnValue(Date.parse(mandate.expires_at) + 10 * 86400000)
  expect((await api.getOrder(mandate.order_id)).escrow).toBe('HELD')
  const failed = await api.markDelivered(mandate.order_id, { matches: false })
  expect(failed).toMatchObject({ status: 'FAILED', escrow: 'REFUNDED' })
  expect(await api.getWallet()).toMatchObject({ balance: 20000, escrow: 0 })
  expect(snapshot().ledger.reduce((sum, entry) => sum + entry.amount, 0)).toBe(0)
})

test('checkout snapshots keep orders viewable after listing changes and removal', async () => {
  const mandate = await purchase()
  await request((state) => {
    state.products[0].prod_name = 'Renamed'
    state.products[0].variants[0].color = 'Different'
  })
  expect((await api.getOrder(mandate.order_id)).product.prod_name).toBe('Cotton joggers')
  await request((state) => { state.products = state.products.filter((item) => item.product_id !== 'prd_0108775') })
  expect(await api.getOrder(mandate.order_id)).toMatchObject({ product: { prod_name: 'Cotton joggers' }, variant: { color: 'Dark Blue', size: 'M' } })
  expect(await api.getOrders()).toHaveLength(1)
})

test('private reads stay scoped while another demo user can operate the fulfilment simulator', async () => {
  const mandate = await purchase()
  await api.signIn({ user_id: 'usr_02' })
  expect(await api.getOrders()).toEqual([])
  expect(await api.getWallet()).toMatchObject({ balance: 20000, escrow: 0 })
  await expect(api.getOrder(mandate.order_id)).rejects.toThrow('not found')
  await api.markShipped(mandate.order_id)
  expect(await api.markDelivered(mandate.order_id, { matches: false })).toMatchObject({ status: 'FAILED', escrow: 'REFUNDED' })
  expect(await api.getWallet()).toMatchObject({ balance: 20000 })
  await api.signIn({ user_id: 'usr_01' })
  expect(await api.getWallet()).toMatchObject({ balance: 20000, escrow: 0 })
  await api.signOut()
  await expect(api.markShipped(mandate.order_id)).rejects.toThrow('Sign in')
  await expect(api.addDemoFunds(5000)).rejects.toThrow('Sign in')
  await expect(api.getWallet()).rejects.toThrow('Sign in')
})

test('unshipped cancellation resolves the order and restores funds and stock once', async () => {
  const mandate = await purchase()
  await api.revokeAuthorization(mandate.intent_id)
  expect(await api.getOrder(mandate.order_id)).toMatchObject({ status: 'REVOKED', escrow: 'REFUNDED', shipped_at: null })
  expect(await api.getWallet()).toMatchObject({ balance: 20000, escrow: 0 })
  expect(snapshot().products[0].variants.find((item) => item.variant_id === 'var_0108775015_M').stock).toBe(10)
  const before = snapshot()
  await expect(api.revokeAuthorization(mandate.intent_id)).rejects.toThrow('already finished')
  expect(snapshot()).toEqual(before)
})
