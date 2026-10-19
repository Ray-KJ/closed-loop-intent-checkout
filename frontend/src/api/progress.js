// Reconnect a read-only stream. A disconnect must never repeat a run or purchase.
export function followProgress({ connect, snapshot, active = () => true, onEvent, onError }) {
  const controller = new AbortController()
  let timer, wake, lastEventId, stopped = false
  const pause = (delay) => new Promise((resolve) => { wake = resolve; timer = setTimeout(resolve, delay) })
  async function follow() {
    let delay = 1000
    while (!stopped && active()) {
      let failure
      try {
        await connect({ signal: controller.signal, lastEventId, onEvent: (event) => {
          if (stopped || !active()) return
          if (/^\d+$/.test(event.id || '')) lastEventId = event.id
          delay = 1000
          onEvent(event)
        } })
      } catch (error) {
        if (stopped || error.name === 'AbortError') return
        failure = error
        onError(error)
        if ([401, 404].includes(error.status)) return
      }
      if (stopped || !active()) return
      try {
        const detail = await snapshot(controller.signal)
        if (stopped || !active()) return
        onEvent({ event: 'stream.snapshot', data: detail })
        if (detail.expired || (!detail.watching && detail.latest_run?.state !== 'running')) return
      } catch (error) {
        if (stopped || error.name === 'AbortError') return
        if (!failure) onError(error)
        if ([401, 404].includes(error.status)) return
      }
      if (stopped) return
      await pause(delay)
      delay = Math.min(delay * 2, 10000)
    }
  }
  void follow()
  return () => { stopped = true; controller.abort(); clearTimeout(timer); wake?.() }
}
