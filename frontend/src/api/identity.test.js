import { afterEach, beforeEach, expect, test, vi } from 'vitest'

const key = 'relay.demo.v2'
let api
const snapshot = () => JSON.parse(localStorage.getItem(key))
beforeEach(async () => {
  vi.resetModules()
  const storage = new Map()
  vi.stubGlobal('localStorage', { getItem: (name) => storage.get(name) ?? null, setItem: (name, value) => storage.set(name, value) })
  api = await import('./index')
})
afterEach(() => vi.unstubAllGlobals())

test('predefined users switch without passwords and seed each wallet only once', async () => {
  expect(await api.getDemoUsers()).toHaveLength(3)
  const sam = await api.signIn({ user_id: 'usr_02' })
  const first = snapshot()
  expect(await api.getWallet()).toMatchObject({ balance: 20000 })
  expect(first.ledger.reduce((sum, entry) => sum + entry.amount, 0)).toBe(0)
  await api.signOut()
  expect(await api.getUser()).toBeNull()
  expect(await api.signIn({ user_id: 'usr_02' })).toEqual(sam)
  expect(snapshot().ledger).toEqual(first.ledger)
})

test('unknown users cannot create identities or seed extra funds', async () => {
  const before = snapshot()
  await expect(api.signIn({ user_id: 'missing' })).rejects.toThrow('known demo user')
  await expect(api.signIn({ email: 'new@example.com', password: 'ignored' })).rejects.toThrow('known demo user')
  expect(snapshot()).toEqual(before)
})

test('simulated passkey survives switching away and module reload', async () => {
  await api.signIn({ user_id: 'usr_02' })
  await api.createPasskey()
  await api.signOut()
  await expect(api.createPasskey()).rejects.toThrow('Sign in')
  vi.resetModules()
  api = await import('./index')
  expect(await api.getUser()).toBeNull()
  expect(await api.signIn({ user_id: 'usr_02' })).toMatchObject({ hasPasskey: true })
})

test('legacy identities and purchases survive adding predefined demo users', async () => {
  const saved = snapshot()
  saved.accounts = [{ user_id: 'usr_old', email: 'old@example.com', hasPasskey: true }]
  saved.user = saved.accounts[0]
  saved.orders = [{ order_id: 'existing-order' }]
  localStorage.setItem(key, JSON.stringify(saved))
  vi.resetModules()
  api = await import('./index')
  expect(await api.getDemoUsers()).toHaveLength(4)
  expect(await api.getUser()).toMatchObject({ user_id: 'usr_old', hasPasskey: true })
  expect(snapshot().orders).toEqual(saved.orders)
  expect(snapshot().ledger).toEqual(saved.ledger)
})

test('catalogue upgrade preserves existing orders and stock', async () => {
  const saved = snapshot()
  saved.catalogue_version = 1
  saved.sellers = [saved.sellers[0]]
  saved.products = [saved.products[0]]
  saved.products[0].variants[0].stock = 0
  saved.orders = [{ order_id: 'existing-order' }]
  localStorage.setItem(key, JSON.stringify(saved))
  expect((await api.getSellers()).sellers).toHaveLength(3)
  const { request } = await import('./store')
  await request(() => true)
  expect(snapshot().products[0].variants[0].stock).toBe(0)
  expect(snapshot().orders).toEqual(saved.orders)
  expect(snapshot().ledger).toEqual(saved.ledger)
})

test('queued rejected writes roll back without blocking the next request', async () => {
  const { request } = await import('./store')
  const failure = request((state) => { state.user = null; throw new Error('rollback') })
  const next = api.getUser()
  await expect(failure).rejects.toThrow('rollback')
  expect((await next).email).toBe('alex@example.com')
})

test('blocked browser storage retains switching in memory', async () => {
  vi.stubGlobal('localStorage', { getItem: () => { throw new Error('blocked') }, setItem: () => { throw new Error('blocked') } })
  await api.signOut()
  expect(await api.getUser()).toBeNull()
  const sam = await api.signIn({ user_id: 'usr_02' })
  expect(await api.getUser()).toEqual(sam)
})
