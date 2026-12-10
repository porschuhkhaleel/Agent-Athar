import { getTelemetry, simulateBreach, resetSimulation } from '../api'
import { usePolling } from '../usePolling'

export default function TelemetryPanel() {
  const { data, error, loading, refresh } = usePolling(getTelemetry, 2000)

  const act = async (fn) => { try { await fn() } finally { refresh() } }

  if (loading) return <p>Loading telemetry...</p>
  if (error) return <p className="text-red-600">Telemetry unavailable: {error}</p>

  return (
    <section className={`rounded-xl border p-4 ${data.breach ? 'border-red-500 bg-red-50' : 'bg-white'}`}>
      <h2 className="text-lg font-semibold">Live Telemetry</h2>
      <p className="text-sm text-gray-500">
        Source: {data.source} · Updated: {data.updatedAt}
      </p>
      <div className="mt-3 flex gap-6 text-2xl">
        <div>Fridge: {data.fridgeC} °C</div>
        <div>Room: {data.roomC} °C</div>
      </div>
      {data.breach && (
        <p className="mt-2 font-bold text-red-700">COOLING BREACH: warning alarm active</p>
      )}
      <div className="mt-4 flex gap-2">
        <button className="rounded bg-orange-600 px-3 py-2 text-white"
          onClick={() => act(simulateBreach)}>Simulate cooling breach</button>
        <button className="rounded border px-3 py-2"
          onClick={() => act(resetSimulation)}>Reset</button>
      </div>
    </section>
  )
}
