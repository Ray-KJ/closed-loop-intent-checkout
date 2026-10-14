import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { makeDraft } from '../mocks/agent'

let api, storage, fetch, mandate, patched
beforeEach(async () => {
  vi.resetModules()
  vi.stubEnv('VITE_API_MODE', 'core')
  vi.stubEnv('VITE_CORE_INTENT_SCHEMA', 'single')
  storage = new Map()
  vi.stubGlobal('localStorage', { getItem: (key) => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value), removeItem: (key) => storage.delete(key) })
  mandate = { ...makeDraft(), raw_request: 'navy cotton joggers', intent_id: 'int_core', user_id: 'usr_01', status: 'DRAFT', expired: false, created_at: '2026-10-14T00:00:00Z' }
  patched = null
  fetch = vi.fn(async (url, options) => {
    let body
    if (url === '/api/passkeys') body = []
    else if (url === '/api/catalog/sellers') body = { sellers: [{ seller_id: 'sel_03', name: 'Relay Clothing' }] }
    else if (url === '/api/catalog/options') body = { categories: ['Trousers'], colors: ['Black', 'Dark Blue'], sizes: ['XS', 'S', 'M', 'L', 'XL'] }
    else if (url === '/api/intents' && options.method === 'POST') body = mandate
    else if (url === '/api/intents/int_core' && options.method === 'PATCH') { patched = JSON.parse(options.body); body = mandate }
    else if (url === '/api/intents/int_core') body = { mandate, latest_cart: null, verdict: null, log: [] }
    else return new Response(JSON.stringify({ detail: 'Not Found' }), { status: 404 })
    return new Response(JSON.stringify(body))
  })
  vi.stubGlobal('fetch', fetch)
  api = await import('./index')
  await api.signIn({ user_id: 'usr_01' })
})
afterEach(() => { vi.unstubAllGlobals(); vi.unstubAllEnvs() })

test('Core adapter keeps a single-product total budget and sends permission edits separately', async () => {
  const draft = { ...makeDraft(), raw_request: 'navy cotton joggers' }
  await api.createAuthorization(draft)
  const create = fetch.mock.calls.find(([url, options]) => url === '/api/intents' && options.method === 'POST')
  expect(JSON.parse(create[1].body)).toEqual({ raw_request: draft.raw_request, mode: draft.mode })
  expect(patched).toEqual({ hard: draft.hard, soft: draft.soft, seller_allowlist: draft.seller_allowlist, expires_at: draft.expires_at })
  expect(patched.hard.max_price).toBe(6000)
  expect(storage.has('relay.demo.v2')).toBe(false)
  expect(fetch.mock.calls.every(([, options]) => options.headers['X-Demo-User'] === 'usr_01')).toBe(true)
})

test('optional old-contract adapter sends exactly one slot without turning total budget into unit price', async () => {
  vi.stubEnv('VITE_CORE_INTENT_SCHEMA', 'slots')
  vi.resetModules()
  api = await import('./index')
  mandate = { ...mandate, slots: [{ id: 'slot1', hard: { ...mandate.hard, max_price: null }, soft: [] }], max_total: 6000 }
  delete mandate.hard; delete mandate.soft
  const result = await api.createAuthorization({ ...makeDraft(), raw_request: 'navy cotton joggers' })
  expect(patched.slots).toHaveLength(1)
  expect(patched.slots[0].hard.max_price).toBeNull()
  expect(patched.max_total).toBe(6000)
  expect(result.hard.max_price).toBe(6000)
})

test('missing signing endpoint cannot produce a mock signature or wallet state', async () => {
  await expect(api.registerAuthorization('int_core')).rejects.toThrow('not found')
  expect(storage.has('relay.demo.v2')).toBe(false)
  await expect(api.addDemoFunds(100)).rejects.toThrow('unavailable in Core mode')
})
