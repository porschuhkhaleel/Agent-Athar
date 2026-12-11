import { useState } from 'react'
import { fmtTime, runAgent } from '../api'
import { Badge, ErrorNote, Icon, btn } from './ui'

// Chips only fill the goal box: the agent itself decides which tools the goal needs.
const EXAMPLES = [
  'Prevent stockouts, minimize expiry losses, and protect cold-chain integrity',
  'Prevent stockouts at BR-1',
  'Check what expires in the next 6 months',
  'Is the fridge safe?',
  'دقق ملفات المخزون الجديدة',
]

export function modeBadge(mode, detail) {
  if (mode === 'refused') return <Badge tone="gray" icon="shield">Refused by safety screen</Badge>
  if (mode === 'llm') return <Badge tone="teal" icon="spark">{detail}</Badge>
  if (mode === 'llm_fallback') return <Badge tone="amber" icon="alert">LLM failed mid-run → offline</Badge>
  return <Badge tone="gray" icon="bolt">Offline deterministic mode</Badge>
}

export function GoalBox({ onRan }) {
  const [goal, setGoal] = useState(EXAMPLES[0])
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)

  async function run(e) {
    e?.preventDefault()
    setBusy(true); setErr(null)
    try {
      onRan?.(await runAgent(goal))
    } catch (ex) {
      setErr(ex.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={run} className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm" aria-label="Agent goal">
      <label htmlFor="goal" className="text-sm font-semibold text-slate-900">Give the agent a goal</label>
      <div className="mt-2 flex flex-col gap-2 sm:flex-row">
        <input id="goal" value={goal} onChange={(e) => setGoal(e.target.value)} maxLength={500} dir="auto"
          placeholder="e.g. Prevent stockouts at BR-1"
          className="flex-1 rounded-xl border border-slate-300 px-4 py-2.5 text-base focus:border-teal-600 focus:outline-none focus:ring-2 focus:ring-teal-600/20" />
        <button type="submit" className={`${btn.primary} px-6 py-2.5 text-base`} disabled={busy || !goal.trim()}>
          <Icon name="bolt" /> {busy ? 'Agent working...' : 'Run agent'}
        </button>
      </div>
      <div className="mt-3 flex flex-wrap gap-2">
        {EXAMPLES.map((x) => (
          <button key={x} type="button" onClick={() => setGoal(x)} dir="auto"
            className="rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-xs text-slate-700 hover:border-teal-300 hover:bg-teal-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-teal-700">
            {x}
          </button>
        ))}
      </div>
      {err && <div className="mt-3"><ErrorNote>{err}</ErrorNote></div>}
    </form>
  )
}

const KIND_ICON = { plan: 'list', tool: 'bolt', summary: 'spark', refusal: 'shield', fallback: 'alert', rejected_call: 'x', note: 'list' }

function toolLine(step) {
  const r = step.result || {}
  if (r.error) return `Error: ${r.error}`
  switch (step.tool) {
    case 'audit_inventory_files': {
      const n = r.new_files_audited || []
      return n.length
        ? n.map((f) => `${f.file}: ${f.rows_clean}/${f.rows_total} clean, ${f.rows_flagged} flagged`).join(' · ')
        : `No new files. ${r.active_inventory_rows} stock rows, ${r.open_flagged_rows} flagged rows open.`
    }
    case 'forecast_demand':
      return `${r.sku_site_pairs} SKU/branch pairs. Lowest cover: ${(r.lowest_days_of_stock || []).slice(0, 3).map((x) => `${x.sku}@${x.site} ${x.days_of_stock} d`).join(', ')}`
    case 'build_purchase_orders':
      return `${(r.bundles || []).map((b) => `${b.supplier}: ${b.bundle_total_jod.toFixed(2)} JOD (min ${b.min_order_jod})`).join(' · ') || 'Nothing needs ordering.'}` +
        `${r.deferred_below_minimum?.length ? ` · ${r.deferred_below_minimum.length} deferred below minimum` : ''}` +
        `${r.already_pending?.length ? ` · ${r.already_pending.length} line(s) already pending` : ''}`
    case 'triage_expiry':
      return `${(r.decisions || []).map((d) => `${d.sku} ${d.action.toLowerCase()} ${d.quantity}${d.to ? ` → ${d.to}` : ''}`).join(' · ') || 'No new near-expiry actions.'}` +
        `${r['needs_human (hold)']?.length ? ` · ${r['needs_human (hold)'].length} held for a human` : ''}` +
        `${r.already_pending?.length ? ` · ${r.already_pending.length} already pending` : ''}`
    case 'check_cold_chain':
      return (r.zones || []).map((z) => `${z.zone}: ${z.status}${z.alarm ? ` (alarm ${z.alarm.tier}, ${z.alarm.action})` : ''}`).join(' · ')
    default:
      return JSON.stringify(r).slice(0, 160)
  }
}

export function AgentTrace({ run }) {
  if (!run) return <p className="text-sm text-slate-500">No run yet. Give the agent a goal above.</p>
  return (
    <div>
      <div className="flex flex-wrap items-center gap-2">
        {modeBadge(run.mode, run.mode_detail)}
        <span className="text-xs text-slate-500">Run #{run.run_id ?? run.id} · {fmtTime(run.created_at) || 'just now'}</span>
      </div>
      <p className="mt-2 text-sm text-slate-800"><b>Goal:</b> <span dir="auto">{run.goal}</span></p>
      {run.mode === 'llm_fallback' || run.mode_detail?.includes('failed') ? (
        <p className="mt-1 text-xs text-amber-800">{run.mode_detail}</p>
      ) : null}
      <ol className="relative mt-3 space-y-3 border-l-2 border-slate-200 pl-5">
        {run.trace.map((s) => (
          <li key={s.step} className="relative">
            <span className={`absolute -left-[29px] flex h-6 w-6 items-center justify-center rounded-full ring-4 ring-white ${
              s.status === 'error' || s.kind === 'rejected_call' ? 'bg-red-100 text-red-700' : s.kind === 'tool' ? 'bg-teal-100 text-teal-800' : 'bg-slate-100 text-slate-600'}`}>
              <Icon name={KIND_ICON[s.kind] || 'list'} className="h-3.5 w-3.5" />
            </span>
            <div className="text-sm">
              <span className="font-semibold text-slate-900">
                {s.kind === 'tool' ? s.tool : s.kind === 'summary' ? 'Summary' : s.kind === 'plan' ? 'Plan' : s.kind === 'refusal' ? 'Refused' : s.kind}
              </span>
              <span className="ml-2 text-xs text-slate-500">
                {s.kind === 'tool' && Object.keys(s.args || {}).length ? `${JSON.stringify(s.args)} · ` : ''}
                decided by {s.decided_by}{s.duration_ms != null ? ` · ${s.duration_ms} ms` : ''}
              </span>
              <p className="mt-0.5 text-slate-700" dir="auto">{s.kind === 'tool' ? toolLine(s) : s.message}</p>
            </div>
          </li>
        ))}
      </ol>
    </div>
  )
}
