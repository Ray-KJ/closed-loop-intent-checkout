import { readyPurchase } from '../test/purchases'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { awaitingRunSnapshot, canApproveCart, hasRetainedCart, runMessage, shouldFollow } from '../lib/purchase'
let api, request
beforeEach(async () => {
  vi.resetModules()
  const storage = new Map()
  vi.stubGlobal('localStorage', { getItem: (key) => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value) })
  api = await import('./index')
  ;({ request } = await import('./store'))
})
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks() })
async function authorize(product, variant, budget = 4000, mode = 'autonomous', soft) {
  await api.createPasskey()
  const { draft } = await api.getAgentSetup(product, variant)
  const mandate = await api.createAuthorization(readyPurchase({ ...draft, mode, hard: { ...draft.hard, max_price: budget }, ...(soft ? { soft } : {}) }))
  await api.registerAuthorization(mandate.intent_id)
  await api.approveAuthorization(mandate.intent_id)
  return mandate.intent_id
}

test('no match watches, a cheaper trap is blocked, and a later matching drop buys exactly one product', async () => {
  const id = await authorize('prd_0108775', 'var_0108775015_M')
  // Keep this UI fixture focused on one real product and one near miss.
  await request((state) => { state.products = state.products.filter((product) => ['prd_0108775', 'prd_9000012'].includes(product.product_id)); state.products[0].variants = state.products[0].variants.filter((variant) => variant.variant_id === 'var_0108775015_M') })
  const first = await api.runAuthorization(id)
  expect(first).toMatchObject({ status: 'APPROVED', watching: true, latest_run: { outcome: 'no_match' } })
  expect((await api.getAuthorizations())[0].watching).toBe(true)
  await api.setDemoPrice('var_9000012015_M', 3499)
  const blocked = await api.getAuthorization(id)
  expect(blocked).toMatchObject({ status: 'APPROVED', watching: true, latest_run: { trigger: 'price_drop', outcome: 'blocked' }, verdict: { overall: 'fail' } })
  expect((await api.getWallet()).balance).toBe(20000)
  await api.setDemoPrice('var_0108775015_M', 3999)
  const bought = await api.getAuthorization(id)
  expect(bought).toMatchObject({ status: 'FULFILLING', watching: false, latest_run: { trigger: 'price_drop', outcome: 'checked_out' } })
  expect(bought.latest_cart.items).toHaveLength(1)
  expect(bought.latest_cart.items[0].variant_id).toBe('var_0108775015_M')
  expect((await api.getWallet()).balance).toBe(16001)
  await api.setDemoPrice('var_0108775015_M', 3899)
  expect(await api.getOrders()).toHaveLength(1)
})

test('a confirm-mode fail cannot be approved but an exception can', async () => {
  const failedId = await authorize('prd_9000012', 'var_9000012015_M', 6000, 'confirm', [{ id: 's1', text: 'relaxed fit' }])
  const failed = await api.runAuthorization(failedId)
  expect(failed).toMatchObject({ watching: true, latest_run: { outcome: 'blocked' } })
  expect(canApproveCart(failed)).toBe(false)
  await expect(api.approveCart(failedId)).rejects.toThrow('cannot be approved')
  const id = await authorize('prd_0108775', 'var_0108775015_M', 6000, 'confirm', [{ id: 's1', text: 'machine washable' }])
  const unknown = await api.runAuthorization(id)
  expect(unknown.verdict.overall).toBe('exception')
  expect(canApproveCart(unknown)).toBe(true)
  expect((await api.approveCart(id)).status).toBe('FULFILLING')
})

test('a confirm failure keeps watching and a later price drop triggers another check', async () => {
  const id = await authorize('prd_9000012', 'var_9000012015_M', 5000, 'confirm', [{ id: 's1', text: 'relaxed fit' }])
  await request((state) => {
    state.products = state.products.filter((product) => ['prd_0108775', 'prd_9000012'].includes(product.product_id))
    for (const product of state.products) product.variants = product.variants.filter((variant) => variant.variant_id.endsWith('_M'))
    state.products.find((product) => product.product_id === 'prd_0108775').variants[0].price = 5500
  })
  const blocked = await api.runAuthorization(id)
  expect(blocked).toMatchObject({ latest_run: { outcome: 'blocked' }, watching: true, verdict: { overall: 'fail' } })
  await api.setDemoPrice('var_0108775015_M', 3999)
  const afterDrop = await api.getAuthorization(id)
  expect(afterDrop).toMatchObject({ latest_run: { trigger: 'price_drop', state: 'completed' } })
  expect(afterDrop.latest_run.run_id).not.toBe(blocked.latest_run.run_id)
  expect(afterDrop.order_id).toBeNull()
  expect((await api.getWallet()).balance).toBe(20000)
})

test('a newer no-match run retains an earlier confirm cart and rechecks it on approval', async () => {
  const id = await authorize('prd_0108775', 'var_0108775015_M', 6000, 'confirm', [{ id: 's1', text: 'cotton' }])
  await request((state) => { state.products = state.products.filter((product) => product.product_id === 'prd_0108775'); state.products[0].variants = state.products[0].variants.filter((variant) => variant.variant_id === 'var_0108775015_M') })
  const first = await api.runAuthorization(id)
  await request((state) => { state.products[0].variants[0].stock = 0 })
  const second = await api.runAuthorization(id)
  expect(second.latest_run.outcome).toBe('no_match')
  expect(second.latest_cart).toEqual(first.latest_cart)
  expect(second.verdict).toEqual(first.verdict)
  expect(hasRetainedCart(second)).toBe(true)
  expect(canApproveCart(second)).toBe(true)
  expect(runMessage(second)).toContain('earlier run')
  await expect(api.approveCart(id)).rejects.toThrow('Price or stock changed')
  expect((await api.getWallet()).balance).toBe(20000)
  await request((state) => { state.products[0].variants[0].stock = 10 })
  expect((await api.approveCart(id)).status).toBe('FULFILLING')
})

test('an in-progress run blocks approval without moving demo funds', async () => {
  const id = await authorize('prd_0108775', 'var_0108775015_M', 6000, 'confirm')
  await api.runAuthorization(id)
  await request((state) => { state.authorizations.find((value) => value.intent_id === id).latest_run.state = 'running' })
  const value = await api.getAuthorization(id)
  expect(canApproveCart(value)).toBe(false)
  expect(hasRetainedCart(value)).toBe(false)
  await expect(api.approveCart(id)).rejects.toThrow('agent is already running')
  expect((await api.getWallet()).balance).toBe(20000)
  expect(await api.getOrders()).toHaveLength(0)
})

test('expiry and revocation prevent price-triggered runs', async () => {
  const expiredId = await authorize('prd_0108775', 'var_0108775015_M', 1)
  await api.runAuthorization(expiredId)
  const expires = (await api.getAuthorization(expiredId)).expires_at
  vi.spyOn(Date, 'now').mockReturnValue(Date.parse(expires))
  expect((await api.setDemoPrice('var_0108775015_M', 3000)).runs_started).toEqual([])
  expect((await api.getAuthorization(expiredId)).expired).toBe(true)
  const id = await authorize('prd_0108775', 'var_0108775015_M', 1)
  await api.runAuthorization(id)
  await api.revokeAuthorization(id)
  expect((await api.setDemoPrice('var_0108775015_M', 2000)).runs_started).toEqual([])
})

test('a price rise starts no run and demo funding validates the shared maximum', async () => {
  const id = await authorize('prd_0108775', 'var_0108775015_M', 1)
  await api.runAuthorization(id)
  expect((await api.setDemoPrice('var_0108775015_M', 9999)).runs_started).toEqual([])
  await expect(api.addDemoFunds(100001)).rejects.toThrow('1,000')
})

test('UI state follows the run and server flags instead of guessing from timestamps', () => {
  const mandate = { status: 'APPROVED', expired: false, expires_at: '2000-01-01T00:00:00Z', watching: true, latest_run: { state: 'completed', outcome: 'blocked' } }
  expect(shouldFollow(mandate)).toBe(true)
  expect(runMessage(mandate)).toContain('Watching for a price drop')
  expect(shouldFollow({ ...mandate, expired: true })).toBe(false)
  expect(runMessage({ ...mandate, latest_run: { state: 'failed', reason: 'llm_unavailable' } })).toContain('language-model service')
})


test('a pending run handles an empty page and ends when its snapshot or a later run arrives', () => {
  expect(awaitingRunSnapshot(null, undefined, null)).toBe(false)
  const request = { intent_id: 'i1', run_id: 'r2', previousRunId: 'r1' }
  expect(awaitingRunSnapshot({ latest_run: { run_id: 'r1' } }, 'i1', request)).toBe(true)
  expect(awaitingRunSnapshot({ latest_run: { run_id: 'r2' } }, 'i1', request)).toBe(false)
  expect(awaitingRunSnapshot({ latest_run: { run_id: 'r3' } }, 'i1', request)).toBe(false)
  expect(awaitingRunSnapshot(null, 'i1', { intent_id: 'i1', previousRunId: null })).toBe(true)
})


test('a price drop persists when a watching buyer has insufficient funds', async () => {
  const id = await authorize('prd_0108775', 'var_0108775015_M', 1)
  await api.runAuthorization(id)
  await request((state) => { state.ledger = state.ledger.filter((entry) => entry.account !== `wallet:${state.user.user_id}`) })
  const result = await api.setDemoPrice('var_0108775015_M', 1)
  expect(result.price).toBe(1)
  expect((await api.getProduct('prd_0108775')).variants.find((variant) => variant.variant_id === 'var_0108775015_M').price).toBe(1)
  expect((await api.getAuthorization(id)).latest_run).toMatchObject({ state: 'completed', outcome: 'checkout_failed', reason: 'insufficient_funds' })
  expect(await api.getOrders()).toHaveLength(0)
})
