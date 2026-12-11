import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'

// Runs `fetcher(signal)` whenever `key` changes; `key === null` skips the call.
// `resetKey` names *what* is fetched (e.g. filters + page) while `key` also
// includes the poll tick. Data is kept across refetches of the same resetKey,
// so polling does not flash a loading state, but is dropped as soon as the
// resetKey changes, so a new filter never shows rows from the old one.
// `mutate(data)` replaces the data locally (e.g. with a PATCH response).
export function useApi(fetcher, key, resetKey = '') {
  // `doneKey` is the key of the last finished request; loading is derived from it.
  const [state, setState] = useState({ data: null, error: null, at: null, doneKey: null, resetKey: null })
  const fetcherRef = useRef(fetcher)

  useEffect(() => {
    fetcherRef.current = fetcher
  })

  useEffect(() => {
    if (key === null) return undefined
    const controller = new AbortController()
    fetcherRef.current(controller.signal).then(
      (data) => setState({ data, error: null, at: new Date(), doneKey: key, resetKey }),
      (error) => {
        if (error?.name === 'AbortError') return
        setState((s) =>
          s.resetKey === resetKey
            ? { ...s, error, doneKey: key }
            : { data: null, error, at: null, doneKey: key, resetKey },
        )
      },
    )
    return () => controller.abort()
  }, [key, resetKey])

  const mutate = useCallback((data) => setState((s) => ({ ...s, data, at: new Date() })), [])

  if (key === null) return { data: null, error: null, at: null, loading: false, mutate }
  const current = state.resetKey === resetKey
  return {
    data: current ? state.data : null,
    error: current ? state.error : null,
    at: current ? state.at : null,
    loading: state.doneKey !== key,
    mutate,
  }
}

// Increments every `intervalMs` while the tab is visible, and once when the tab
// becomes visible again. Use the returned value as part of a `useApi` key.
export function usePollingTick(intervalMs) {
  const [tick, setTick] = useState(0)
  useEffect(() => {
    const bump = () => {
      if (!document.hidden) setTick((t) => t + 1)
    }
    const id = setInterval(bump, intervalMs)
    document.addEventListener('visibilitychange', bump)
    return () => {
      clearInterval(id)
      document.removeEventListener('visibilitychange', bump)
    }
  }, [intervalMs])
  const refresh = useCallback(() => setTick((t) => t + 1), [])
  return [tick, refresh]
}

// True while the media query matches (e.g. the detail panel is an overlay).
export function useMediaQuery(query) {
  const subscribe = useCallback(
    (onChange) => {
      const mql = window.matchMedia(query)
      mql.addEventListener('change', onChange)
      return () => mql.removeEventListener('change', onChange)
    },
    [query],
  )
  return useSyncExternalStore(subscribe, () => window.matchMedia(query).matches)
}
