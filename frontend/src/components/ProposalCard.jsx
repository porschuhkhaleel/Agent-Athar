import { useMemo, useState } from 'react'
import { apiUrl, decide, fmtTime, jod } from '../api'
import { Badge, Icon, btn } from './ui'

const TYPE = {
  PURCHASE_ORDER: { label: 'Purchase order', icon: 'cart', tone: 'teal' },
  EXPIRY_TRIAGE: { label: 'Expiry triage', icon: 'clock', tone: 'amber' },
  COLD_CHAIN_QUARANTINE: { label: 'Cold-chain quarantine', icon: 'thermo', tone: 'red' },
}

function returnPolicy(months, credit) {
  if (months === null || months === undefined) return 'Return policy not on file'
  if (!months) return 'No returns accepted'
  return `Returns within ${months} months of expiry${credit ? ` (${credit}% credit)` : ''}`
}

// Turns an approval row into what the card shows. `lines` are the editable rows.
function describe(row) {
  const p = row.payload || {}
  if (row.action_type === 'PURCHASE_ORDER') {
    const items = p.items || []
    return {
      title: p.supplier ? `Order from ${p.supplier}` : 'Supplier order',
      value: p.bundle_total_jod, valueLabel: 'Bundle total',
      facts: [
        ['Supplier minimum', `${jod(p.min_order_jod)} · ${p.meets_minimum ? 'met' : 'NOT met'}`],
        ['Return policy', returnPolicy(p.return_window_months, p.return_credit_pct)],
        ['Lead time', p.lead_time_days ? `${p.lead_time_days} days` : '-'],
      ],
      columns: ['Item', 'Site', 'Stock left', 'Order qty', 'Line'],
      lines: items.map((it) => ({
        key: `${it.sku}@${it.location}`, qty: it.proposed_qty, qtyField: 'proposed_qty',
        cells: [<><b className="font-semibold">{it.name}</b> <span className="text-slate-500">{it.sku}</span>{it.reason !== 'reorder' && <span className="ml-1 text-xs text-amber-700">(top-up)</span>}</>,
          it.location, it.days_of_stock != null ? `${it.on_hand} u · ${it.days_of_stock} d` : `${it.on_hand} u`],
        unit: it.unit_price_jod,
      })),
    }
  }
  if (row.action_type === 'EXPIRY_TRIAGE') {
    const b = p.near_expiry_batches || []
    const total = b.reduce((s, x) => s + Number(x.quantity || 0) * Number(x.unit_price_jod || 0), 0)
    return {
      title: `Near-expiry stock at ${p.source_site || b[0]?.location || '-'}`,
      value: total, valueLabel: 'Stock value moved',
      facts: [['Horizon', `${p.horizon_days || 180} days`], ['Rule', 'Transfer vs return chosen by JOD preserved']],
      columns: ['Item / batch', 'Expiry', 'Action', 'Qty', 'Value'],
      lines: b.map((x) => ({
        key: `${x.sku}/${x.batch}/${x.action}`, qty: x.quantity, qtyField: 'quantity',
        cells: [<><b className="font-semibold">{x.name}</b> <span className="text-slate-500">{x.batch}</span></>,
          <span>{x.expiry_date} <span className="text-amber-700">({x.days_left} d)</span></span>,
          x.action === 'TRANSFER'
            ? <Badge tone="teal" icon="truck">Transfer to {x.to_location}</Badge>
            : <Badge tone="blue" icon="refresh">Return · {returnPolicy(x.return_window_months)}</Badge>],
        unit: x.unit_price_jod,
      })),
    }
  }
  if (row.action_type === 'COLD_CHAIN_QUARANTINE') {
    const b = p.affected_batches || []
    return {
      title: `Quarantine ${p.zone} stock at ${p.location || 'BR-1'}`,
      value: p.jod_at_risk, valueLabel: 'JOD at risk',
      facts: [
        ['Temperature', `${(p.trajectory_c || []).map((t) => Number(t).toFixed(1)).join(' → ')} °C (safe ${p.limit})`],
        ['Duration', `${p.duration_min ?? '-'} min, ${p.breach_samples ?? '-'} readings`],
        ['Store', p.store_status],
      ],
      columns: ['Item / batch', 'Expiry', 'Include', 'Qty', 'Value'],
      lines: b.map((x) => ({
        key: `${x.sku}/${x.batch}`, include: true, qty: x.quantity,
        cells: [<><b className="font-semibold">{x.name}</b> <span className="text-slate-500">{x.batch}</span></>, x.expiry_date],
        unit: x.unit_price_jod,
      })),
    }
  }
  return {
    title: row.action_type, value: p.value_jod, valueLabel: 'Value', facts: Object.entries(p).slice(0, 4).map(([k, v]) => [k, String(v)]),
    columns: [], lines: [],
  }
}

function buildEdited(row, edits) {
  const p = JSON.parse(JSON.stringify(row.payload))
  if (row.action_type === 'PURCHASE_ORDER') {
    p.items = p.items.map((it) => ({ ...it, proposed_qty: Number(edits[`${it.sku}@${it.location}`] ?? it.proposed_qty) }))
      .filter((it) => it.proposed_qty > 0)
      .map((it) => ({ ...it, line_jod: Number((it.proposed_qty * it.unit_price_jod).toFixed(2)) }))
    p.bundle_total_jod = Number(p.items.reduce((s, it) => s + it.line_jod, 0).toFixed(2))
    p.meets_minimum = p.bundle_total_jod >= Number(p.min_order_jod || 50)
  } else if (row.action_type === 'EXPIRY_TRIAGE') {
    p.near_expiry_batches = p.near_expiry_batches.map((x) => ({ ...x, quantity: Number(edits[`${x.sku}/${x.batch}/${x.action}`] ?? x.quantity) }))
      .filter((x) => x.quantity > 0)
  } else if (row.action_type === 'COLD_CHAIN_QUARANTINE') {
    p.affected_batches = p.affected_batches.filter((x) => edits[`${x.sku}/${x.batch}`] !== false)
    p.jod_at_risk = Number(p.affected_batches.reduce((s, x) => s + x.quantity * x.unit_price_jod, 0).toFixed(2))
  }
  return p
}

function dispatchText(d) {
  if (!d) return 'Not sent'
  if (d.label) return d.label // Sent / Not configured / Failed: reason
  if (d.status === 'SENT') return 'Sent'
  if (String(d.status || '').startsWith('SKIPPED')) return 'Not configured'
  return 'Failed'
}

export default function ProposalCard({ row, onDone }) {
  const t = TYPE[row.action_type] || { label: row.action_type, icon: 'file', tone: 'gray' }
  const d = useMemo(() => describe(row), [row])
  const pending = row.status === 'PENDING_APPROVAL'
  const [editing, setEditing] = useState(false)
  const [edits, setEdits] = useState({})
  const [busy, setBusy] = useState(null)
  const [err, setErr] = useState(null)
  const [override, setOverride] = useState(false)
  const result = row.result
  // Purchase orders: live check of the (edited) total against the supplier minimum. The server enforces the same rule.
  const po = row.action_type === 'PURCHASE_ORDER' && row.payload?.items
  const draft = po ? buildEdited(row, editing ? edits : {}) : null
  const minimum = po ? Number(row.payload.min_order_jod || 50) : 0
  const below = po && pending && draft.bundle_total_jod < minimum

  async function send(decision) {
    setBusy(decision); setErr(null)
    try {
      const useOverride = decision !== 'REJECT' && below && override
      await decide(row.id, decision, decision === 'EDIT' ? buildEdited(row, edits) : null,
        decision === 'EDIT' ? 'Edited by pharmacist before approval' + (useOverride ? '; sent below supplier minimum' : '') : null,
        useOverride)
      setEditing(false); setOverride(false)
      onDone?.()
    } catch (e) {
      setErr(e.message)
    } finally {
      setBusy(null)
    }
  }

  const isQuarantine = row.action_type === 'COLD_CHAIN_QUARANTINE'
  return (
    <article className={`rounded-2xl border bg-white shadow-sm ${pending ? 'border-slate-200' : 'border-slate-100 opacity-95'}`}>
      <div className="flex flex-wrap items-start justify-between gap-3 px-5 pt-4">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone={t.tone} icon={t.icon}>{t.label}</Badge>
            <span className="text-xs text-slate-500">#{row.id} · proposed {fmtTime(row.created_at)}</span>
          </div>
          <h3 className="mt-1.5 text-lg font-semibold text-slate-900">{d.title}</h3>
        </div>
        <div className="text-right">
          <div className="text-xs font-medium uppercase tracking-wide text-slate-500">{d.valueLabel}</div>
          <div className={`text-2xl font-bold tabular-nums ${isQuarantine ? 'text-red-700' : 'text-slate-900'}`}>{jod(d.value)}</div>
        </div>
      </div>

      <dl className="mt-3 grid gap-x-6 gap-y-1 px-5 text-sm sm:grid-cols-3">
        {d.facts.map(([k, v]) => (
          <div key={k}><dt className="text-xs text-slate-500">{k}</dt><dd className="font-medium text-slate-800">{v}</dd></div>
        ))}
      </dl>

      {d.lines.length > 0 && (
        <div className="mx-5 mt-3 max-h-60 overflow-auto rounded-lg border border-slate-100">
          <table className="w-full min-w-[520px] text-sm">
            <thead className="sticky top-0 bg-white">
              <tr className="border-b border-slate-200 text-left text-xs uppercase tracking-wide text-slate-500">
                {d.columns.map((c, i) => <th key={c} className={`py-2 pl-3 pr-3 font-semibold ${i >= d.columns.length - 2 ? 'text-right' : ''}`}>{c}</th>)}
              </tr>
            </thead>
            <tbody>
              {d.lines.map((l) => {
                const included = edits[l.key] !== false
                const qty = isQuarantine ? l.qty : Number(edits[l.key] ?? l.qty)
                return (
                  <tr key={l.key} className={`border-b border-slate-100 ${isQuarantine && !included ? 'opacity-40' : ''}`}>
                    {l.cells.map((c, i) => <td key={i} className="py-2 pl-3 pr-3 align-top">{c}</td>)}
                    {isQuarantine && (
                      <td className="py-2 pr-3 align-top">
                        {editing ? (
                          <input type="checkbox" checked={included} aria-label={`Include ${l.key}`}
                            onChange={(e) => setEdits({ ...edits, [l.key]: e.target.checked })} className="h-4 w-4 accent-teal-700" />
                        ) : 'Yes'}
                      </td>
                    )}
                    <td className="py-2 pr-3 text-right align-top tabular-nums">
                      {editing && !isQuarantine ? (
                        <input type="number" min="0" step="1" value={edits[l.key] ?? l.qty} aria-label={`Quantity for ${l.key}`}
                          onChange={(e) => setEdits({ ...edits, [l.key]: e.target.value })}
                          className="w-20 rounded-md border border-slate-300 px-2 py-1 text-right" />
                      ) : qty}
                    </td>
                    <td className="py-2 pr-3 text-right align-top tabular-nums">{(qty * Number(l.unit || 0)).toFixed(2)}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      <div className="mx-5 mt-3 rounded-xl bg-slate-50 px-4 py-3 text-sm text-slate-700">
        <div className="mb-1 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-teal-800">
          <Icon name="spark" className="h-3.5 w-3.5" /> Why the agent proposed this
        </div>
        <p className="leading-relaxed">{row.reasoning}</p>
      </div>

      {below && (
        <div className="mx-5 mt-3 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900" role="status">
          <p className="flex items-center gap-1.5 font-semibold"><Icon name="flag" /> Below supplier minimum</p>
          <p className="mt-1">
            {row.payload.supplier} needs at least {jod(minimum)}; this order is {jod(draft.bundle_total_jod)}{' '}
            (short by {jod(minimum - draft.bundle_total_jod)}). The supplier may refuse it or charge a fee.
          </p>
          <label className="mt-2 flex items-center gap-2 font-medium">
            <input type="checkbox" checked={override} onChange={(e) => setOverride(e.target.checked)} className="h-4 w-4 accent-amber-700" />
            Send below minimum anyway (recorded in the audit log and on the PDF)
          </label>
        </div>
      )}

      {err && <p className="mx-5 mt-3 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-800" role="alert">{err}</p>}

      {pending ? (
        <div className="flex flex-wrap gap-2 px-5 py-4">
          {editing ? (
            <>
              <button className={btn.primary} disabled={!!busy || (below && !override)} onClick={() => send('EDIT')}
                title={below && !override ? 'Below the supplier minimum: tick "Send below minimum anyway" or raise the quantities' : undefined}>
                <Icon name="check" /> {busy === 'EDIT' ? 'Saving...' : 'Save changes & approve'}
              </button>
              <button className={btn.outline} disabled={!!busy} onClick={() => { setEditing(false); setEdits({}); setOverride(false) }}>Cancel</button>
            </>
          ) : (
            <>
              <button className={btn.primary} disabled={!!busy || (below && !override)} onClick={() => send('APPROVE')}>
                <Icon name="check" /> {busy === 'APPROVE' ? 'Approving...' : 'Approve'}
              </button>
              <button className={btn.secondary} disabled={!!busy || d.lines.length === 0} onClick={() => setEditing(true)}>Edit</button>
              <button className={btn.outline} disabled={!!busy} onClick={() => send('REJECT')}>
                <Icon name="x" /> {busy === 'REJECT' ? 'Rejecting...' : 'Reject'}
              </button>
            </>
          )}
        </div>
      ) : (
        <div className="mx-5 my-4 rounded-xl border border-slate-200 px-4 py-3 text-sm">
          <div className="flex flex-wrap items-center gap-2">
            {row.status === 'APPROVED'
              ? <>
                  <Badge tone="green" icon="check">Approved{result?.edited ? ' (edited)' : ''}</Badge>
                  {result?.below_minimum_override && <Badge tone="amber" icon="flag">Sent below supplier minimum (override)</Badge>}
                </>
              : <Badge tone="gray" icon="x">{row.status === 'REJECTED' ? 'Rejected' : row.status}</Badge>}
            <span className="text-slate-500">{fmtTime(row.decided_at)}</span>
          </div>
          {result?.documents?.length ? (
            <ul className="mt-2 flex flex-wrap gap-2">
              {result.documents.map((doc) => (
                <li key={doc.doc_id}>
                  <a href={apiUrl(doc.url)} target="_blank" rel="noreferrer"
                    className="inline-flex items-center gap-1.5 rounded-lg bg-teal-50 px-3 py-1.5 font-semibold text-teal-800 ring-1 ring-teal-600/20 hover:bg-teal-100">
                    <Icon name="file" /> {doc.doc_id}.pdf <span className="font-normal text-teal-700">· {jod(doc.total_jod)}</span>
                  </a>
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-2 text-slate-600">No document generated and no external action taken.</p>
          )}
          {result?.dispatch && (
            <p className="mt-2 text-xs text-slate-500">
              In-app PDF: available · Discord: {dispatchText(result.dispatch.discord)} · Email: {dispatchText(result.dispatch.email)}
              {result.stock_changes?.length ? ` · ${result.stock_changes.length} stock change(s) recorded` : ''}
            </p>
          )}
        </div>
      )}
    </article>
  )
}
