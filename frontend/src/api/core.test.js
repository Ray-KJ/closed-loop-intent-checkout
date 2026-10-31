import { readyPurchase } from '../test/purchases'
import { briefRequest } from '../lib/brief'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { makeDraft } from '../mocks/agent'

let api, storage, fetch, mandate, detail, patched, order, wallet, parseResult
const credentials = { challenge: 'AQ', rpId: 'localhost', allowCredentials: [], userVerification: 'required', timeout: 60000 }
beforeEach(async () => {
  vi.resetModules()
  vi.stubEnv('VITE_API_MODE', 'core')
  vi.stubEnv('VITE_COLLECTION_PREVIEW', '0')
  // An obsolete local flag cannot switch Core back to the removed flat proposal.
  vi.stubEnv('VITE_CORE_INTENT_SCHEMA', 'single')
  storage = new Map()
  vi.stubGlobal('localStorage', { getItem: (key) => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value), removeItem: (key) => storage.delete(key) })
  const draft = readyPurchase(makeDraft())
  mandate = { intent_id: 'int_core', user_id: 'usr_01', raw_request: 'navy cotton joggers', mode: 'confirm', slots: [{ id: 'slot1', hard: { ...draft.hard, max_price: null }, soft: [] }], max_total: 6000, seller_allowlist: null, expires_at: draft.expires_at, status: 'DRAFT', expired: false, watching: false, created_at: '2026-10-19T00:00:00Z' }
  detail = { mandate, latest_cart: null, verdict: null, log: [], latest_run: null, run_events: [], order_id: null, signing_options: null, cart_approval_options: null }
  order = { order_id: 'ord_1', intent_id: 'int_core', cart_hash: 'sha256:example', amount: 4999, escrow: 'HELD', shipped_at: null, delivered_at: null, created_at: '2026-10-19T01:00:00Z', status: 'FULFILLING', mode: 'confirm', seller_id: 'sel_03', seller_name: 'Relay Clothing', items: [{ slot: 'slot1', product_id: 'prd_0525500', variant_id: 'var_0525500035_M', prod_name: 'Mike jogger', category: 'Trousers', color: 'Dark Blue', size: 'M', qty: 1, unit_price: 4999, image_url: null }] }
  wallet = { balance: 15001, escrow_held: 4999, entries: [{ entry_id: 1, account: 'wallet:usr_01', amount: 4999, ref: 1, kind: 'refund', order_id: 'ord_1', at: '2026-10-19T01:00:00Z' }] }
  patched = null
  parseResult = { slots: [{ id: 'slot1', hard: { category: 'Trousers', color: ['Black'], size: 'M', qty: 1, max_price: null }, soft: [] }], max_total: 4000, reply: 'Updated the whole brief.' }
  fetch = vi.fn(async (url, options) => {
    let body
    if (url === '/api/passkeys') body = []
    else if (url === '/api/catalog/sellers') body = { sellers: [{ seller_id: 'sel_03', name: 'Relay Clothing' }] }
    else if (url === '/api/catalog/options') body = { categories: ['Trousers'], colors: ['Black', 'Dark Blue'], sizes: ['XS', 'S', 'M', 'L', 'XL'] }
    else if (url === '/api/catalog/products/prd_0525500') body = { product_id: 'prd_0525500', prod_name: 'Mike jogger', category: 'Trousers', detail_desc: 'Synthetic listing.', seller_id: 'sel_03', variants: [] }
    else if (url === '/api/intents' && options.method === 'POST') body = mandate
    else if (url === '/api/intents') body = [mandate]
    else if (url === '/api/intents/collect') body = { draft: { slots: parseResult.slots, max_total: parseResult.max_total }, status: 'ready', confirmed_fields: ['max_total', ...['category', 'color', 'size', 'qty', 'max_price'].map((field) => `slot1.hard.${field}`)], missing_fields: [], reply: parseResult.reply }
    else if (url === '/api/intents/int_core' && options.method === 'PATCH') { patched = JSON.parse(options.body); Object.assign(mandate, patched); body = mandate }
    else if (url === '/api/intents/int_core/sign') { mandate.status = 'APPROVED'; body = mandate }
    else if (url === '/api/intents/int_core/run') body = { intent_id: 'int_core', run_id: 'run_1' }
    else if (url === '/api/intents/int_core/approve-cart') body = { intent_id: 'int_core', status: 'FULFILLING', order_id: 'ord_1' }
    else if (url === '/api/intents/int_core') body = detail
    else if (url === '/api/orders') body = { orders: [order] }
    else if (url === '/api/orders/ord_1') body = { ...order, verdict: { overall: 'exception', constraints: [] }, log: [] }
    else if (url === '/api/wallet' || url === '/api/wallet/demo-funds') body = wallet
    else return new Response(JSON.stringify({ detail: 'Not Found' }), { status: 404 })
    return new Response(JSON.stringify(body))
  })
  vi.stubGlobal('fetch', fetch)
  api = await import('./index')
  await api.signIn({ user_id: 'usr_01' })
})
afterEach(() => { vi.unstubAllGlobals(); vi.unstubAllEnvs(); vi.restoreAllMocks() })

test('one-product UI always sends one slot and maps total budget without a unit-price limit', async () => {
  const draft = readyPurchase(makeDraft())
  await api.createAuthorization(draft)
  const create = fetch.mock.calls.find(([url, options]) => url === '/api/intents' && options.method === 'POST')
  expect(JSON.parse(create[1].body)).toEqual({ raw_request: briefRequest(draft), mode: draft.mode })
  expect(patched).toEqual({ slots: [{ id: 'slot1', hard: { ...draft.hard, max_price: null }, soft: draft.soft }], max_total: 6000, seller_allowlist: null, expires_at: draft.expires_at })
  expect(storage.has('relay.demo.v2')).toBe(false)
  expect(fetch.mock.calls.every(([, options]) => options.headers['X-Demo-User'] === 'usr_01')).toBe(true)
})

test('order requirement labels use the existing intent read without fetching current catalog data or verdict', async () => {
  detail.verdict = { overall: 'fail', constraints: [] }
  fetch.mockClear()
  const value = await api.getOrderRequirements('int_core')
  expect(fetch.mock.calls).toHaveLength(1)
  expect(fetch.mock.calls[0][0]).toBe('/api/intents/int_core')
  expect(value.hard.max_price).toBe(6000)
  expect(value.slots).toEqual(mandate.slots)
  expect(value).not.toHaveProperty('verdict')
})

test('partial edits preserve untouched requirements and the stored slot id', async () => {
  mandate.slots[0].id = 'top'
  mandate.slots[0].hard.color = ['Dark Blue']
  await api.updateAuthorization('int_core', { soft: [{ id: 's1', text: 'cotton' }] })
  expect(patched.slots[0]).toMatchObject({ id: 'top', hard: { color: ['Dark Blue'], qty: 1 }, soft: [{ id: 's1', text: 'cotton' }] })
  expect(patched.max_total).toBe(6000)
})

test('chat sends current slots and replaces the complete returned draft while retaining request context', async () => {
  const draft = readyPurchase(makeDraft())
  const result = await api.sendAgentMessage('black, under $40', draft)
  const request = fetch.mock.calls.find(([url]) => url === '/api/intents/collect')
  expect(JSON.parse(request[1].body).current).toMatchObject({ slots: [{ id: 'slot1' }], max_total: 6000 })
  expect(result.patch).toMatchObject({ hard: { category: 'Trousers', color: ['Black'], max_price: 4000 }, soft: [], raw_request: expect.stringContaining('Black') })
})

test('LLM-backed collection and creation have a longer deadline while ordinary reads keep theirs', async () => {
  const timeout = vi.spyOn(AbortSignal, 'timeout')
  await api.sendAgentMessage('black, under $40', readyPurchase(makeDraft()))
  expect(timeout.mock.calls.map(([milliseconds]) => milliseconds)).toEqual([60000])
  timeout.mockClear()
  await api.createAuthorization(readyPurchase(makeDraft()))
  expect(timeout.mock.calls[0][0]).toBe(60000)
  expect(timeout.mock.calls.slice(1).every(([milliseconds]) => milliseconds === 30000)).toBe(true)
})

test.each(['llm_unavailable', 'request_timeout'])('failed chat preserves confirmed choices and can be resent without resetting: %s', async (reason) => {
  const draft = readyPurchase(makeDraft())
  const before = structuredClone(draft)
  const message = 'with cat on top'
  if (reason === 'llm_unavailable') fetch.mockResolvedValueOnce(new Response(JSON.stringify({ detail: { reasons: [reason] } }), { status: 503 }))
  else fetch.mockRejectedValueOnce(new DOMException('Timed out', 'TimeoutError'))
  fetch.mockClear()
  await expect(api.sendAgentMessage(message, draft)).rejects.toMatchObject({ message: expect.stringContaining('existing choices are unchanged'), reasons: [reason] })
  expect(draft).toEqual(before)
  expect(fetch).toHaveBeenCalledTimes(1)
  const firstBody = fetch.mock.calls[0][1].body
  await api.sendAgentMessage(message, draft)
  expect(fetch).toHaveBeenCalledTimes(2)
  expect(fetch.mock.calls[1][1].body).toBe(firstBody)
})

test.each([
  { unit: 2500, total: 4500 },
  { unit: 2500, total: null },
  { unit: null, total: 4500 },
])('parse, follow-up, local save, create and partial edits preserve both caps: $unit / $total', async ({ unit, total }) => {
  parseResult.slots[0].hard = { ...parseResult.slots[0].hard, max_price: unit, qty: 2 }
  parseResult.max_total = total
  const draft = { ...makeDraft(), raw_request: 'two black tees', ...(await api.sendAgentMessage('two black tees', makeDraft())).patch }
  expect(draft).toMatchObject({ unit_max_price: unit, hard: { max_price: total, qty: 2 } })
  await api.sendAgentMessage('keep those limits', draft)
  const followUp = fetch.mock.calls.filter(([url]) => url === '/api/intents/collect').at(-1)
  expect(JSON.parse(followUp[1].body).current).toMatchObject({ slots: [{ hard: { max_price: unit, qty: 2 } }], max_total: total })
  await api.saveAgentDraft(draft, [])
  const saved = (await api.getAgentSetup()).draft
  expect(saved).toMatchObject({ unit_max_price: unit, hard: { max_price: total } })
  const created = await api.createAuthorization(saved)
  expect(patched).toMatchObject({ slots: [{ hard: { max_price: unit, qty: 2 } }], max_total: total })
  expect(patched).not.toHaveProperty('unit_max_price')
  expect(created).toMatchObject({ unit_max_price: unit, hard: { max_price: total } })
  await api.updateAuthorization('int_core', { soft: [{ id: 's1', text: 'cotton' }] })
  expect(patched).toMatchObject({ slots: [{ hard: { max_price: unit, qty: 2 } }], max_total: total })
  await api.updateAuthorization('int_core', { hard: { ...created.hard, qty: 3 } })
  expect(patched).toMatchObject({ slots: [{ hard: { max_price: unit, qty: 3 } }], max_total: total })
})

test('editing either cap does not overwrite the other, and null explicitly clears only its cap', async () => {
  mandate.slots[0].hard.max_price = 2500
  await api.updateAuthorization('int_core', { unit_max_price: 2000 })
  expect(patched).toMatchObject({ slots: [{ hard: { max_price: 2000 } }], max_total: 6000 })
  const current = await api.getAuthorization('int_core')
  await api.updateAuthorization('int_core', { hard: { ...current.hard, max_price: null } })
  expect(patched).toMatchObject({ slots: [{ hard: { max_price: 2000 } }], max_total: null })
  await api.updateAuthorization('int_core', { unit_max_price: null })
  expect(patched).toMatchObject({ slots: [{ hard: { max_price: null } }], max_total: null })
})

test.each([0, -1, 1.5, '2500'])('local save rejects an invalid per-item cap %s', async (unit_max_price) => {
  await expect(api.saveAgentDraft({ ...makeDraft(), raw_request: 'black tee', unit_max_price }, [])).rejects.toThrow('per-item price cap')
})

test('Core orders render bought snapshots without catalog lookups or mock product/variant fields', async () => {
  const [list] = await api.getOrders()
  const value = await api.getOrder('ord_1')
  expect(list).toMatchObject({ product: { prod_name: 'Mike jogger', category: 'Trousers', seller_name: 'Relay Clothing', image_url: null }, variant: { color: 'Dark Blue', size: 'M' }, cart: { items: [{ qty: 1, unit_price: 4999 }] } })
  expect(value.verdict.overall).toBe('exception')
  expect(fetch.mock.calls.some(([url]) => url.includes('/catalog/products'))).toBe(false)
})

test('wallet uses escrow_held and preserves reason and order metadata', async () => {
  expect(await api.getWallet()).toMatchObject({ escrow_held: 4999, currency: 'SGD', entries: [{ kind: 'refund', order_id: 'ord_1' }] })
})

test('demo top-ups work in Core mode with a stable retry key and bounded integer cents', async () => {
  await api.addDemoFunds(5000, 'retry-once')
  await api.addDemoFunds(5000, 'retry-once')
  const calls = fetch.mock.calls.filter(([url]) => url === '/api/wallet/demo-funds')
  expect(calls).toHaveLength(2)
  expect(calls.every(([, request]) => request.headers['Idempotency-Key'] === 'retry-once' && request.body === '{"amount":5000}')).toBe(true)
  const before = fetch.mock.calls.length
  for (const amount of [0, -1, 0.5, 100001]) await expect(api.addDemoFunds(amount)).rejects.toThrow('1,000')
  expect(fetch.mock.calls).toHaveLength(before)
})

test('products obtain seller names from the seller list', async () => {
  expect(await api.getProduct('prd_0525500')).toMatchObject({ seller_name: 'Relay Clothing' })
})

test('a failed cart is rejected before invoking WebAuthn or payment', async () => {
  detail.verdict = { overall: 'fail', constraints: [] }
  detail.cart_approval_options = credentials
  await expect(api.approveCart('int_core')).rejects.toThrow('cannot be approved')
  expect(fetch.mock.calls.some(([url]) => url.endsWith('/approve-cart'))).toBe(false)
})

test('a running agent is rejected before opening the signing prompt or posting approval', async () => {
  detail.latest_run = { state: 'running', run_id: 'in_progress' }
  detail.cart_approval_options = credentials
  const get = vi.fn()
  vi.stubGlobal('navigator', { credentials: { get } })
  await expect(api.approveCart('int_core')).rejects.toMatchObject({ status: 409, reasons: ['run_in_progress'] })
  expect(get).not.toHaveBeenCalled()
  expect(fetch.mock.calls.some(([url]) => url.endsWith('/approve-cart'))).toBe(false)
})

test('run returns its real id and never sends an idempotency header', async () => {
  expect(await api.runAuthorization('int_core')).toMatchObject({ run_id: 'run_1', run_started: true })
  const request = fetch.mock.calls.find(([url]) => url.endsWith('/run'))
  expect(request[1].headers['Idempotency-Key']).toBeUndefined()
})

test('missing signing endpoints cannot produce a fake credential or initialize mock funds', async () => {
  await expect(api.registerAuthorization('int_core')).rejects.toThrow('not found')
  expect(storage.has('relay.demo.v2')).toBe(false)
})


test('a reload resumes signing from the options rebuilt in detail', async () => {
  mandate.status = 'REGISTERED'
  detail.signing_options = credentials
  vi.stubGlobal('isSecureContext', true)
  vi.stubGlobal('PublicKeyCredential', function () {})
  const bytes = new Uint8Array([1]).buffer
  const get = vi.fn().mockResolvedValue({ id: 'AQ', response: { authenticatorData: bytes, clientDataJSON: bytes, signature: bytes } })
  vi.stubGlobal('navigator', { credentials: { get } })
  const result = await api.approveAuthorization('int_core')
  expect(result.status).toBe('APPROVED')
  expect(new Uint8Array(get.mock.calls[0][0].publicKey.challenge)).toEqual(new Uint8Array([1]))
  const post = fetch.mock.calls.find(([url]) => url.endsWith('/sign'))
  expect(JSON.parse(post[1].body)).toEqual({ credential_id: 'AQ', authenticator_data: 'AQ', client_data_json: 'AQ', signature: 'AQ' })
})

test('a changed reviewed cart cannot be signed silently', async () => {
  detail.verdict = { overall: 'pass', cart_hash: 'sha256:new', constraints: [] }
  detail.cart_approval_options = credentials
  await expect(api.approveCart('int_core', { expectedCartHash: 'sha256:reviewed', idempotencyKey: 'same-action' })).rejects.toThrow('cart changed')
  expect(fetch.mock.calls.some(([url]) => url.endsWith('/approve-cart'))).toBe(false)
})

test('legacy chat responses cannot silently restore default quantity or budget', async () => {
  const draft = makeDraft()
  const before = structuredClone(draft)
  fetch.mockResolvedValueOnce(new Response(JSON.stringify(parseResult)))
  await expect(api.sendAgentMessage('I want a dress', draft)).rejects.toThrow('not enabled requirement collection')
  expect(draft).toEqual(before)
  expect(storage.has('relay.demo.v2')).toBe(false)
})

test('unfinished confirmed answers and conversation survive a module reload in Core mode', async () => {
  const { updateBrief } = await import('../lib/brief')
  const draft = updateBrief(makeDraft(), 'max_total', 5000)
  const messages = [{ role: 'user', text: 'light colors, $50 total' }]
  await api.saveAgentDraft(draft, messages)
  vi.resetModules()
  const reloaded = await import('./index')
  const setup = await reloaded.getAgentSetup()
  expect(setup.draft.hard).toMatchObject({ qty: null, max_price: 5000 })
  expect(setup.draft.collection.confirmed_fields).toEqual(['max_total'])
  expect(setup.messages).toEqual(messages)
  expect(storage.has('relay.demo.v2')).toBe(false)
})

test('collection mode sends null unanswered values and confirmation metadata without fabricating permissions', async () => {
  await api.sendAgentMessage('I want light colors', makeDraft())
  const [, call] = fetch.mock.calls.find(([url]) => url.endsWith('/intents/collect'))
  const data = JSON.parse(call.body)
  expect(data.current).toMatchObject({ slots: [{ hard: { qty: null, category: null, color: null, size: null, max_price: null } }], max_total: null })
  expect(data.confirmed_fields).toEqual([])
  expect(data.pending_switch).toBe(false)
  expect(data).not.toHaveProperty('collection')
  expect(Object.keys(data).sort()).toEqual(['confirmed_fields', 'current', 'pending_switch', 'raw_request'])
})

test('old size alternatives are cleared before collection and block creation before any write', async () => {
  const draft = { ...readyPurchase(makeDraft()), preview_sizes: ['S', 'M'] }
  await api.sendAgentMessage('lower the budget', draft)
  const [, request] = fetch.mock.calls.find(([url]) => url.endsWith('/intents/collect'))
  const body = JSON.parse(request.body)
  expect(body.current.slots[0].hard.size).toBeNull()
  expect(body.current.slots[0].hard).not.toHaveProperty('size_allowlist')
  expect(body.confirmed_fields).not.toContain('slot1.hard.size')
  expect(body.confirmed_fields).not.toContain('slot1.hard.size_allowlist')
  const writes = fetch.mock.calls.filter(([url, options]) => url === '/api/intents' && options.method === 'POST').length
  await expect(api.createAuthorization(draft)).rejects.toThrow('one size')
  expect(fetch.mock.calls.filter(([url, options]) => url === '/api/intents' && options.method === 'POST')).toHaveLength(writes)
})

test('an old saved multi-size brief survives load/save/reload with choices intact and size pending', async () => {
  const original = readyPurchase(makeDraft())
  original.hard.size = ['S', 'M']
  original.collection.confirmed_fields.push('slot1.hard.size_allowlist')
  original.unit_max_price = 2500
  original.soft = [{ id: 'material', text: 'cotton' }]
  const messages = [{ role: 'user', text: 'S or M would work' }]
  storage.set('relay.core.brief.v1.usr_01', JSON.stringify({ user_id: 'usr_01', draft: original, messages }))
  const loaded = await api.getAgentSetup()
  expect(loaded.draft.needs_size_selection).toBe(true)
  expect(loaded.draft.hard).toMatchObject({ ...original.hard, size: null })
  expect(loaded.draft.soft).toEqual(original.soft)
  expect(loaded.draft.unit_max_price).toBe(2500)
  expect(loaded.messages).toEqual(messages)
  await api.saveAgentDraft(loaded.draft, messages)
  vi.resetModules()
  api = await import('./index')
  const restored = await api.getAgentSetup()
  expect(restored.draft).toEqual(loaded.draft)
  expect(restored.messages).toEqual(messages)
  expect(restored.draft.collection.confirmed_fields).not.toContain('slot1.hard.size')
  expect(restored.draft.collection.confirmed_fields).not.toContain('slot1.hard.size_allowlist')
})

test.each([404, 405])('a Core without the collect route (%s) shows chat unavailable without fallback', async (status) => {
  fetch.mockResolvedValueOnce(new Response(JSON.stringify({ detail: 'Not available' }), { status }))
  await expect(api.sendAgentMessage('size M', makeDraft())).rejects.toThrow('not enabled requirement collection')
  expect(fetch.mock.calls.some(([url]) => url.endsWith('/intents/parse'))).toBe(false)
  expect(storage.has('relay.demo.v2')).toBe(false)
})

test('a real collect validation 422 is not misreported as an unavailable feature', async () => {
  fetch.mockResolvedValueOnce(new Response(JSON.stringify({ detail: [{ loc: ['body', 'current'], msg: 'Invalid draft' }] }), { status: 422 }))
  await expect(api.sendAgentMessage('size M', makeDraft())).rejects.not.toThrow('not enabled requirement collection')
})

test('live preview allows chat but blocks Core mutations and keeps a separate saved brief', async () => {
  vi.stubEnv('VITE_COLLECTION_PREVIEW', '1')
  vi.resetModules()
  const preview = await import('./index')
  expect(preview.isCollectionPreview).toBe(true)
  await expect(preview.createAuthorization(readyPurchase(makeDraft()))).rejects.toThrow('requirement testing only')
  await expect(preview.addDemoFunds(5000)).rejects.toThrow('requirement testing only')
  await expect(preview.runAuthorization('int_core')).rejects.toThrow('requirement testing only')
  expect(fetch.mock.calls.filter(([, request]) => request.method === 'POST')).toHaveLength(0)
  await preview.sendAgentMessage('I want a dress', makeDraft())
  expect(fetch.mock.calls.filter(([, request]) => request.method === 'POST')).toHaveLength(1)
  await preview.saveAgentDraft(makeDraft(), [])
  expect(storage.has('relay.preview.brief.v1.usr_01')).toBe(true)
  expect(storage.has('relay.core.brief.v1.usr_01')).toBe(false)
  expect(storage.has('relay.demo.v2')).toBe(false)
})
