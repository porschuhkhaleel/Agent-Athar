import { useCallback, useEffect, useRef, useState } from 'react'

// Calls fetcher now, every `ms` milliseconds, and whenever `refreshKey` changes.
export function usePolling(fetcher, ms = 4000, refreshKey = 0) {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [loading, setLoading] = useState(true)
  const fetcherRef = useRef(fetcher)
  fetcherRef.current = fetcher

  const refresh = useCallback(async () => {
    try {
      setData(await fetcherRef.current())
      setError(null)
    } catch (e) {
      setError(e.message)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    refresh()
    const t = setInterval(refresh, ms)
    return () => clearInterval(t)
  }, [refresh, ms, refreshKey])

  return { data, error, loading, refresh }
}
