import { afterEach, beforeEach, expect, test, vi } from 'vitest'

const key = 'relay.demo.v2'
let api
const credentials = { email: 'new@example.com', password: 'demo-password', confirmPassword: 'demo-password' }
const snapshot = () => JSON.parse(localStorage.getItem(key))

beforeEach(async () => {
  vi.resetModules()
  const storage = new Map()
  vi.stubGlobal('localStorage', {
    getItem: (name) => storage.get(name) ?? null,
    setItem: (name, value) => storage.set(name, value),
  })
  api = await import('./index')
})
afterEach(() => vi.unstubAllGlobals())

test('new identities receive seed funds once and never persist passwords', async () => {
  const user = await api.signIn(credentials, true)
  const first = snapshot()
  expect(first.ledger.filter((entry) => entry.account === `wallet:${user.user_id}`)
    .reduce((sum, entry) => sum + entry.amount, 0)).toBe(20000)
  expect(first.ledger.reduce((sum, entry) => sum + entry.amount, 0)).toBe(0)
  expect(JSON.stringify(first)).not.toContain(credentials.password)
  await api.signOut()
  expect(await api.getUser()).toBeNull()
  expect(await api.signIn(credentials)).toEqual(user)
  expect(snapshot().ledger).toEqual(first.ledger)
})

test.each([
  [{ ...credentials, email: 'invalid' }, 'valid email'],
  [{ ...credentials, password: 'short' }, '8 characters'],
  [{ ...credentials, confirmPassword: 'different' }, 'do not match'],
])('invalid account creation leaves identity and funds unchanged', async (fields, message) => {
  await api.getUser()
  const before = snapshot()
  await expect(api.signIn(fields, true)).rejects.toThrow(message)
  expect(snapshot()).toEqual(before)
})

test('duplicate account creation is rejected without extra seed entries', async () => {
  await api.signIn(credentials, true)
  const before = snapshot()
  await expect(api.signIn(credentials, true)).rejects.toThrow('already exists')
  expect(snapshot()).toEqual(before)
})

test('passkey flag survives logout and module reload and needs a signed-in identity', async () => {
  const user = await api.signIn(credentials, true)
  await api.createPasskey()
  await api.signOut()
  await expect(api.createPasskey()).rejects.toThrow('Sign in')
  vi.resetModules()
  api = await import('./index')
  expect(await api.getUser()).toBeNull()
  expect(await api.signIn(credentials)).toEqual({ ...user, hasPasskey: true })
})

test('catalogue upgrade preserves existing orders, stock and account data', async () => {
  await api.getUser()
  const saved = snapshot()
  saved.catalogue_version = 1
  saved.sellers = [saved.sellers[0]]
  saved.products = [saved.products[0]]
  saved.products[0].variants[0].stock = 0
  saved.orders = [{ order_id: 'existing-order' }]
  saved.authorizations = [{ intent_id: 'existing-intent' }]
  localStorage.setItem(key, JSON.stringify(saved))
  const result = await api.getSellers()
  expect(result.sellers).toHaveLength(3)
  expect(snapshot().products[0].variants[0].stock).toBe(0)
  expect(snapshot().orders).toEqual(saved.orders)
  expect(snapshot().authorizations).toEqual(saved.authorizations)
  expect(snapshot().ledger).toEqual(saved.ledger)
})

test('rejected queued writes roll back and the next request still succeeds', async () => {
  const { request } = await import('./store')
  const failure = request((state) => { state.user = null; throw new Error('rollback') })
  const next = api.getUser()
  await expect(failure).rejects.toThrow('rollback')
  expect((await next).email).toBe('alex@example.com')
})

test('blocked browser storage retains identity changes in memory', async () => {
  vi.stubGlobal('localStorage', {
    getItem: () => { throw new Error('blocked') },
    setItem: () => { throw new Error('blocked') },
  })
  await api.signOut()
  expect(await api.getUser()).toBeNull()
  const user = await api.signIn(credentials, true)
  expect(await api.getUser()).toEqual(user)
})
