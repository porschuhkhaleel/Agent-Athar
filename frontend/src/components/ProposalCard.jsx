import { useState } from 'react'
import { decide } from '../api'

const AMMAN = { timeZone: 'Asia/Amman', dateStyle: 'medium', timeStyle: 'short' }

function formatAmman(iso) {
  if (!iso) return ''
  try {
    return `${new Date(iso).toLocaleString('en-GB', AMMAN)} (Amman)`
  } catch {
    return iso
  }
}

function dispatchLabel(d) {
  if (!d) return 'not sent'
  if (d.status === 'SENT') return 'sent'
  if (String(d.status || '').startsWith('SKIPPED')) return 'not configured'
  return `failed (${d.status})`
}

export default function ProposalCard({ p, onDone }) {
  const [editing, setEditing] = useState(false)
  const [qty, setQty] = useState(p.proposedQty)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const pending = p.status === 'pending'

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
        <dt>Status</dt><dd className="font-semibold uppercase">{p.status}</dd>
      </dl>
      <details className="mt-2 text-sm">
        <summary className="cursor-pointer">AI reasoning</summary>
        <p className="mt-1 whitespace-pre-wrap">{p.aiReasoning}</p>
      </details>

      {!pending && (
        <section className="mt-3 rounded-lg border bg-gray-50 p-3 text-sm" aria-label="Decision result">
          <p>
            <strong className="uppercase">{p.status}</strong>
            {p.decidedAt && <> · {formatAmman(p.decidedAt)}</>}
          </p>
          {p.documents.length > 0 ? (
            <ul className="mt-1 list-disc pl-5">
              {p.documents.map((d) => (
                <li key={d.doc_id}>
                  <a href={d.url} target="_blank" rel="noreferrer" className="font-medium text-blue-700 underline">
                    {d.doc_id}.pdf
                  </a>{' '}
                  ({Number(d.total_jod).toFixed(2)} JOD)
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-1 text-gray-600">No document generated and no external action taken.</p>
          )}
          {p.dispatch && (
            <p className="mt-1 text-gray-600">
              Discord: {dispatchLabel(p.dispatch.discord)} · Email: {dispatchLabel(p.dispatch.email)}
            </p>
          )}
          {p.stockChanges.length > 0 && (
            <p className="mt-1 text-gray-600">{p.stockChanges.length} stock change(s) recorded.</p>
          )}
        </section>
      )}

      {pending && editing && (
        <input type="number" min="1" value={qty} onChange={e => setQty(e.target.value)}
          aria-label="New quantity" className="mt-2 rounded border p-1" />
      )}
      {err && <p className="mt-2 text-sm text-red-600">{err}</p>}
      {pending && (
        <footer className="mt-3 flex gap-2">
          <button disabled={busy} onClick={() => send('approve')}
            className="rounded bg-green-600 px-3 py-1 text-white">Approve</button>
          {editing
            ? <button disabled={busy} onClick={() => send('edit')} className="rounded bg-blue-600 px-3 py-1 text-white">Save edit &amp; approve</button>
            : <button disabled={busy} onClick={() => setEditing(true)} className="rounded border px-3 py-1">Edit</button>}
          <button disabled={busy} onClick={() => send('reject')}
            className="rounded bg-red-600 px-3 py-1 text-white">Reject</button>
        </footer>
      )}
    </article>
  )
}
