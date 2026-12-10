import { getFlaggedRows } from '../api'
import { usePolling } from '../usePolling'

export default function FlaggedRows() {
  const { data, error, loading } = usePolling(getFlaggedRows, 5000)
  if (loading) return <p>Loading flagged rows...</p>
  if (error) return <p className="text-red-600">Could not load flagged rows: {error}</p>
  if (data.length === 0) return <p className="text-gray-500">No flagged rows.</p>
  return (
    <section>
      <h2 className="text-lg font-semibold">Flagged bad rows (not guessed, needs a human)</h2>
      <ul className="mt-2 space-y-2 text-sm">
        {data.map(r => (
          <li key={r.id} className="rounded border border-yellow-400 bg-yellow-50 p-2">
            {r.file} row {r.rowNumber}: {r.reason}
            <pre className="mt-1 overflow-x-auto text-xs">{JSON.stringify(r.rawRow)}</pre>
          </li>
        ))}
      </ul>
    </section>
  )
}
