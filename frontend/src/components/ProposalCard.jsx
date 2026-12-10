import { useState } from 'react'
import { decide } from '../api'

export default function ProposalCard({ p, onDone }) {
  const [editing, setEditing] = useState(false)
  const [qty, setQty] = useState(p.proposedQty)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)

  async function send(action) {
    setBusy(true); setErr(null)
    try {
      await decide(p.id, action === 'edit' ? { action, qty: Number(qty) } : { action })
      setEditing(false)
      onDone()
    } catch (e) { setErr(e.message) } finally { setBusy(false) }
  }

  return (
    <article className="rounded-xl border bg-white p-4 shadow-sm">
      <header className="flex justify-between">
        <h3 className="font-semibold">{p.item} <span className="text-gray-500">({p.sku})</span></h3>
        <span className="text-sm">Risk: {p.risk}</span>
      </header>
      <dl className="mt-2 grid grid-cols-2 gap-1 text-sm">
        <dt>Proposed qty</dt><dd>{p.proposedQty}</dd>
        <dt>Batch expiry</dt><dd>{p.batchExpiry}</dd>
        <dt>Supplier policy</dt><dd>{p.supplierPolicy}</dd>
        <dt>Value</dt><dd>{p.valueJod} JOD</dd>
        <dt>Status</dt><dd>{p.status}</dd>
      </dl>
      <details className="mt-2 text-sm">
        <summary className="cursor-pointer">AI reasoning</summary>
        <p className="mt-1 whitespace-pre-wrap">{p.aiReasoning}</p>
      </details>
      {editing && (
        <input type="number" min="0" value={qty} onChange={e => setQty(e.target.value)}
          className="mt-2 rounded border p-1" />
      )}
      {err && <p className="mt-2 text-sm text-red-600">{err}</p>}
      <footer className="mt-3 flex gap-2">
        <button disabled={busy} onClick={() => send('approve')}
          className="rounded bg-green-600 px-3 py-1 text-white">Approve</button>
        {editing
          ? <button disabled={busy} onClick={() => send('edit')} className="rounded bg-blue-600 px-3 py-1 text-white">Save edit</button>
          : <button disabled={busy} onClick={() => setEditing(true)} className="rounded border px-3 py-1">Edit</button>}
        <button disabled={busy} onClick={() => send('reject')}
          className="rounded bg-red-600 px-3 py-1 text-white">Reject</button>
      </footer>
    </article>
  )
}
