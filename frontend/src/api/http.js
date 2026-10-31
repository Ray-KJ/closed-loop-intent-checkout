import { CORE_BASE } from './config'
import { refusalMessage } from './errors'

export class ApiError extends Error {
  constructor(message, status, detail) {
    super(message); this.status = status; this.detail = detail
    this.reasons = Array.isArray(detail?.reasons) ? detail.reasons : []
    this.field = detail?.field; this.allowed = detail?.allowed; this.value = detail?.value
  }
}
export async function coreRequest(path, { method = 'GET', body, userId, headers = {}, signal, timeoutMs = 30000 } = {}) {
  if (!userId) throw new ApiError('Choose a demo user first.', 401)
  let response
  try {
    response = await fetch(`${CORE_BASE}${path}`, { method, signal: signal || AbortSignal.timeout(timeoutMs), headers: { Accept: 'application/json', 'X-Demo-User': userId, ...(body === undefined ? {} : { 'Content-Type': 'application/json' }), ...headers }, ...(body === undefined ? {} : { body: JSON.stringify(body) }) })
  } catch (error) {
    if (error.name === 'AbortError') throw error
    if (error.name === 'TimeoutError') throw new ApiError('Core took too long to respond. Try again later.', 0, { reasons: ['request_timeout'] })
    throw new ApiError('Core is unavailable. Check the API service and proxy configuration.', 0)
  }
  if (!response.ok) {
    const data = await response.json().catch(() => ({}))
    const detail = data.detail || data.error || data
    throw new ApiError(refusalMessage(detail, response.status), response.status, detail)
  }
  if (response.status === 204) return null
  return response.json()
}

// fetch supports the demo-user header, unlike native EventSource.
export async function readEventStream(path, { userId, onEvent, signal, lastEventId } = {}) {
  if (!userId) throw new ApiError('Choose a demo user first.', 401)
  const response = await fetch(`${CORE_BASE}${path}`, { headers: { Accept: 'text/event-stream', 'X-Demo-User': userId, ...(lastEventId ? { 'Last-Event-ID': lastEventId } : {}) }, signal })
  if (!response.ok) throw new ApiError(`Progress stream unavailable (${response.status}).`, response.status)
  if (!response.headers.get('content-type')?.includes('text/event-stream') || !response.body) throw new Error('Core did not return an SSE progress stream.')
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = '', event = '', data = [], id = lastEventId || ''
  function line(value) {
    if (!value) {
      if (data.length) {
        const raw = data.join('\n')
        let payload
        try { payload = JSON.parse(raw) } catch { payload = raw }
        onEvent({ event: event || 'message', id, data: payload })
      }
      event = ''; data = []
      return
    }
    if (value.startsWith(':')) return
    const colon = value.indexOf(':')
    const field = colon < 0 ? value : value.slice(0, colon)
    const content = colon < 0 ? '' : value.slice(colon + 1).replace(/^ /, '')
    if (field === 'data') data.push(content)
    else if (field === 'event') event = content
    else if (field === 'id' && !content.includes('\0')) id = content
  }
  try {
    while (true) {
      const chunk = await reader.read()
      if (chunk.done) break
      buffer += decoder.decode(chunk.value, { stream: true })
      let boundary
      while ((boundary = buffer.search(/[\r\n]/)) >= 0) {
        if (buffer[boundary] === '\r' && boundary === buffer.length - 1) break
        const value = buffer.slice(0, boundary)
        const width = buffer[boundary] === '\r' && buffer[boundary + 1] === '\n' ? 2 : 1
        buffer = buffer.slice(boundary + width); line(value)
      }
    }
  } finally {
    await reader.cancel().catch(() => {})
    reader.releaseLock()
  }
}
