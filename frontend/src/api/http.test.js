import { afterEach, expect, test, vi } from 'vitest'
import { coreRequest, readEventStream } from './http'
import { enrollPasskey, signWithPasskey, encodeBase64url } from '../lib/webauthn'

afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); vi.useRealTimers() })
test('HTTP carries the selected user in a header and preserves the agreed JSON payload', async () => {
  const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify({ intent_id: 'int_1' }), { status: 201 }))
  vi.stubGlobal('fetch', fetch)
  await coreRequest('/intents', { method: 'POST', userId: 'usr_02', body: { raw_request: 'navy joggers', mode: 'confirm' } })
  expect(fetch.mock.calls[0][0]).toBe('/api/intents')
  expect(fetch.mock.calls[0][1].headers['X-Demo-User']).toBe('usr_02')
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ raw_request: 'navy joggers', mode: 'confirm' })
})

test('missing user, network failure and Core errors never fall back to demo data', async () => {
  const fetch = vi.fn().mockRejectedValue(new Error('offline'))
  vi.stubGlobal('fetch', fetch)
  await expect(coreRequest('/wallet')).rejects.toMatchObject({ status: 401 })
  expect(fetch).not.toHaveBeenCalled()
  await expect(coreRequest('/wallet', { userId: 'usr_01' })).rejects.toMatchObject({ status: 0 })
  fetch.mockResolvedValue(new Response(JSON.stringify({ detail: { reasons: ['expires_too_soon'] } }), { status: 422 }))
  await expect(coreRequest('/intents/int_1/register', { method: 'POST', userId: 'usr_01' })).rejects.toMatchObject({ status: 422, detail: { reasons: ['expires_too_soon'] } })
})

test.each([
  { timeoutMs: undefined, succeeds: false },
  { timeoutMs: 60000, succeeds: true },
])('a 35-second response respects the request deadline: $timeoutMs', async ({ timeoutMs, succeeds }) => {
  vi.useFakeTimers()
  vi.spyOn(AbortSignal, 'timeout').mockImplementation((milliseconds) => {
    const controller = new AbortController()
    setTimeout(() => controller.abort(new DOMException('Timed out', 'TimeoutError')), milliseconds)
    return controller.signal
  })
  vi.stubGlobal('fetch', vi.fn((url, { signal }) => new Promise((resolve, reject) => {
    signal.addEventListener('abort', () => reject(signal.reason), { once: true })
    setTimeout(() => resolve(new Response(JSON.stringify({ reply: 'Updated.' }))), 35000)
  })))
  const result = coreRequest('/intents/collect', { userId: 'usr_01', timeoutMs }).then((data) => ({ data }), (error) => ({ error }))
  await vi.advanceTimersByTimeAsync(35000)
  const outcome = await result
  if (succeeds) expect(outcome.data).toEqual({ reply: 'Updated.' })
  else expect(outcome.error).toMatchObject({ status: 0, reasons: ['request_timeout'], message: expect.stringContaining('too long') })
})

test('explicit cancellation stays an abort instead of being reported as a timeout', async () => {
  const controller = new AbortController()
  controller.abort()
  const timeout = vi.spyOn(AbortSignal, 'timeout')
  vi.stubGlobal('fetch', vi.fn((url, { signal }) => Promise.reject(signal.reason)))
  await expect(coreRequest('/wallet', { userId: 'usr_01', signal: controller.signal })).rejects.toMatchObject({ name: 'AbortError' })
  expect(timeout).not.toHaveBeenCalled()
})

test('SSE carries custom headers and handles split UTF-8, CRLF, ids and multiline events', async () => {
  const bytes = new TextEncoder().encode(': heartbeat\r\nid: 7\r\nevent: verdict\r\ndata: {"quote":\r\ndata: "棉"}\r\n\r\n')
  const stream = new ReadableStream({ start(controller) { for (const byte of bytes) controller.enqueue(new Uint8Array([byte])); controller.close() } })
  const fetch = vi.fn().mockResolvedValue(new Response(stream, { headers: { 'content-type': 'text/event-stream' } }))
  vi.stubGlobal('fetch', fetch)
  const events = []
  await readEventStream('/intents/int_1/events', { userId: 'usr_01', lastEventId: '6', onEvent: (event) => events.push(event) })
  expect(fetch.mock.calls[0][1].headers).toMatchObject({ 'X-Demo-User': 'usr_01', 'Last-Event-ID': '6' })
  expect(events).toEqual([{ event: 'verdict', id: '7', data: { quote: '棉' } }])
})

test('WebAuthn decodes binary options and serializes registration and flat assertions', async () => {
  const buffer = new Uint8Array([255, 1, 42]).buffer
  const encoded = encodeBase64url(buffer)
  const create = vi.fn().mockResolvedValue({ id: encoded, rawId: buffer, type: 'public-key', response: { clientDataJSON: buffer, attestationObject: buffer, getTransports: () => ['internal'] } })
  const get = vi.fn().mockResolvedValue({ id: encoded, response: { authenticatorData: buffer, clientDataJSON: buffer, signature: buffer } })
  vi.stubGlobal('isSecureContext', true)
  vi.stubGlobal('PublicKeyCredential', function () {})
  vi.stubGlobal('navigator', { credentials: { create, get } })
  expect(await enrollPasskey({ challenge: encoded, user: { id: encoded }, excludeCredentials: [{ id: encoded, type: 'public-key' }], authenticatorSelection: { userVerification: 'required' } })).toMatchObject({ response: { clientDataJSON: encoded, attestationObject: encoded, transports: ['internal'] } })
  expect(new Uint8Array(create.mock.calls[0][0].publicKey.challenge)).toEqual(new Uint8Array(buffer))
  expect(await signWithPasskey({ challenge: encoded, userVerification: 'required', allowCredentials: [{ id: encoded, type: 'public-key' }] })).toEqual({ credential_id: encoded, authenticator_data: encoded, client_data_json: encoded, signature: encoded })
  expect(get.mock.calls[0][0].publicKey.userVerification).toBe('required')
})

test('cancelled WebAuthn prompts do not produce a fake credential', async () => {
  vi.stubGlobal('isSecureContext', true)
  vi.stubGlobal('PublicKeyCredential', function () {})
  vi.stubGlobal('navigator', { credentials: { get: vi.fn().mockResolvedValue(null) } })
  await expect(signWithPasskey({ challenge: 'AQ' })).rejects.toThrow('cancelled')
})


test.each([
  [{ reasons: ['unknown_value'], field: 'slots[0].hard.color', allowed: ['Black', 'Dark Blue'], value: 'purple' }, ['purple', 'Black', 'Dark Blue']],
  [{ reasons: ['parse_invalid'], field: 'slots[0].hard.max_price', value: 0 }, ['invalid', '0']],
  [[{ loc: ['body', 'amount'], msg: 'Input should be a valid integer', type: 'int_type' }], ['amount', 'valid integer']],
])('structured refusals and FastAPI validation produce readable hints', async (detail, hints) => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail }), { status: 422 })))
  const error = await coreRequest('/intents', { userId: 'usr_01' }).catch((error) => error)
  for (const hint of hints) expect(error.message).toContain(hint)
  expect(error.detail).toEqual(detail)
})
