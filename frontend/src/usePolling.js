import { useEffect, useState, useCallback } from 'react'

// Calls fetcher now and every `ms` milliseconds. Returns {data, error, loading, refresh}.
export function usePolling(fetcher, ms = 3000) {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [loading, setLoading] = useState(true)

  const refresh = useCallback(async () => {
    try {
      setData(await fetcher())
      setError(null)
    } catch (e) {
      setError(e.message)
    } finally {
      setLoading(false)
    }
  }, [fetcher])

  useEffect(() => {
    refresh()
    const t = setInterval(refresh, ms)
    return () => clearInterval(t)
  }, [refresh, ms])

  return { data, error, loading, refresh }
}
