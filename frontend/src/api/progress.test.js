import { afterEach, expect, test, vi } from 'vitest'
import { followProgress } from './progress'

afterEach(() => vi.useRealTimers())
test('a watching stream survives a completed blocked run and resumes a later price-drop run by cursor', async () => {
  vi.useFakeTimers()
  const onEvent = vi.fn(), onError = vi.fn()
  const connect = vi.fn()
    .mockImplementationOnce(async ({ onEvent }) => { onEvent({ id: '7', event: 'run.started' }); onEvent({ id: '8', event: 'run.completed', data: { outcome: 'blocked' } }) })
    .mockImplementationOnce(async ({ onEvent }) => { onEvent({ id: '9', event: 'run.started', data: { trigger: 'price_drop' } }); onEvent({ id: '10', event: 'run.completed', data: { outcome: 'checked_out' } }) })
  const snapshot = vi.fn().mockResolvedValueOnce({ watching: true, expired: false, latest_run: { state: 'completed', outcome: 'blocked' } }).mockResolvedValueOnce({ watching: false, expired: false, status: 'FULFILLING', latest_run: { state: 'completed', outcome: 'checked_out' } })
  const stop = followProgress({ connect, snapshot, onEvent, onError })
  await vi.advanceTimersByTimeAsync(0)
  expect(connect).toHaveBeenCalledTimes(1)
  await vi.advanceTimersByTimeAsync(1000)
  expect(connect).toHaveBeenCalledTimes(2)
  expect(connect.mock.calls[1][0].lastEventId).toBe('8')
  expect(onEvent.mock.calls.some(([event]) => event.data?.trigger === 'price_drop')).toBe(true)
  expect(onError).not.toHaveBeenCalled()
  await vi.advanceTimersByTimeAsync(10000)
  expect(connect).toHaveBeenCalledTimes(2)
  stop()
})

test('a dropped connection retries only reads and retains its cursor', async () => {
  vi.useFakeTimers()
  const onError = vi.fn()
  const connect = vi.fn().mockImplementationOnce(async ({ onEvent }) => { onEvent({ id: '12', event: 'agent.step' }); throw new TypeError('offline') }).mockResolvedValueOnce()
  const snapshot = vi.fn().mockResolvedValueOnce({ watching: false, latest_run: { state: 'running' } }).mockResolvedValueOnce({ watching: false, expired: true })
  const stop = followProgress({ connect, snapshot, onEvent: vi.fn(), onError })
  await vi.advanceTimersByTimeAsync(1000)
  expect(connect).toHaveBeenCalledTimes(2)
  expect(connect.mock.calls[1][0].lastEventId).toBe('12')
  expect(onError).toHaveBeenCalledOnce()
  stop()
})

test('cleanup aborts the connection and suppresses late events', async () => {
  const onEvent = vi.fn(), snapshot = vi.fn()
  let connection
  const stop = followProgress({ connect: (options) => { connection = options; return new Promise((resolve, reject) => options.signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))) }, snapshot, onEvent, onError: vi.fn() })
  stop()
  connection.onEvent({ id: '1', event: 'run.completed' })
  await Promise.resolve()
  expect(connection.signal.aborted).toBe(true)
  expect(onEvent).not.toHaveBeenCalled()
  expect(snapshot).not.toHaveBeenCalled()
})

test('a missing or unauthorized stream stops instead of looping forever', async () => {
  vi.useFakeTimers()
  const connect = vi.fn().mockRejectedValue(Object.assign(new Error('Not found'), { status: 404 }))
  const snapshot = vi.fn()
  const stop = followProgress({ connect, snapshot, onEvent: vi.fn(), onError: vi.fn() })
  await vi.advanceTimersByTimeAsync(10000)
  expect(connect).toHaveBeenCalledOnce()
  expect(snapshot).not.toHaveBeenCalled()
  stop()
})
