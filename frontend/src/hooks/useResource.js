import { useEffect, useState, useCallback } from 'react'

/** Ignore late responses after navigation or a newer request. */
export function useResource(loader) {
  const [version, setVersion] = useState(0)
  const [state, setState] = useState({ data: null, error: '', loader: null, version: -1 })
  const reload = useCallback(() => setVersion((value) => value + 1), [])
  useEffect(() => {
    let current = true
    Promise.resolve().then(loader).then((data) => {
      if (current) setState({ data, error: '', loader, version })
    }).catch((error) => {
      if (current) setState({ data: null, error: error.message || 'Something went wrong.', loader, version })
    })
    return () => { current = false }
  }, [loader, version])
  const loading = state.loader !== loader || state.version !== version
  return { data: state.loader === loader ? state.data : null, loading, error: loading ? '' : state.error, reload }
}

export function useAction() {
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  async function run(task) {
    setPending(true)
    setError('')
    try { return await task() }
    catch (error) { setError(error.message || 'Something went wrong. Try again.'); return undefined }
    finally { setPending(false) }
  }
  return { pending, error, run, clearError: () => setError('') }
}
