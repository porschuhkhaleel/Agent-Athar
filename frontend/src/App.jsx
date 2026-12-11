import { useState } from 'react'
import { apiUrl, fmtTime, getApprovals, getAuditLog, getHealth, getRuns, resetDemo, setStore } from './api'
import { usePolling } from './usePolling'
import ProposalCard from './components/ProposalCard'
import TelemetryPanel from './components/TelemetryPanel'
import FlaggedRows from './components/FlaggedRows'
import PatientKiosk from './components/PatientKiosk'
import { AgentTrace, GoalBox, modeBadge } from './components/AgentPanel'
import { Badge, Empty, ErrorNote, Icon, Panel, Spinner, btn } from './components/ui'

function TopBar({ health, error, onStore, onReset, busy }) {
  const open = health?.store_status === 'open'
  return (
    <header className="z-10 border-b sm:sticky sm:top-0 border-slate-200 bg-white/95 backdrop-blur">
      <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-teal-700 text-white" aria-hidden="true">
            <svg viewBox="0 0 24 24" className="h-6 w-6" fill="currentColor"><path d="M10 4h4v6h6v4h-6v6h-4v-6H4v-4h6z" /></svg>
          </div>
          <div>
            <div className="text-lg font-bold leading-tight text-slate-900">Agent Athar</div>
            <div className="text-xs text-slate-500">Pharmacy supply agent · every action waits for a pharmacist</div>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {error ? (
            <Badge tone="red" icon="alert">Backend offline</Badge>
          ) : health ? (
            <>
              <Badge tone="green" icon="check">Live</Badge>
              {health.mode === 'llm' ? <Badge tone="teal" icon="spark">{health.mode_label}</Badge> : <Badge tone="gray" icon="bolt">Offline deterministic mode</Badge>}
              <Badge tone={health.sensor_mode === 'serial' ? 'blue' : 'gray'} icon="thermo">Sensors: {health.sensor_label}</Badge>
              {health.background_monitor && (
                <span title={`Checks the cold chain every 30 s and audits files dropped in ${health.background_monitor.inbox}, even with this page closed.${
                  health.background_monitor.last_action ? ` Last action: ${health.background_monitor.last_action}` : ''}${
                  health.background_monitor.serial_error ? ` Arduino: ${health.background_monitor.serial_error}` : ''}`}>
                  <Badge tone={health.background_monitor.running ? 'teal' : 'gray'} icon="clock">
                    Background monitor {health.background_monitor.running ? 'on' : 'off'}
                  </Badge>
                </span>
              )}
              <button onClick={() => onStore(open ? 'closed' : 'open')} disabled={busy}
                className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-semibold ring-1 ring-inset focus-visible:outline focus-visible:outline-2 focus-visible:outline-teal-700 ${
                  open ? 'bg-emerald-50 text-emerald-800 ring-emerald-600/20' : 'bg-slate-800 text-white ring-slate-800'}`}
                title="Toggle store open/closed (decides local buzzer vs remote alarm)">
                <span className={`h-2 w-2 rounded-full ${open ? 'bg-emerald-500' : 'bg-slate-300'}`} />
                Store {open ? 'open' : 'closed'} · switch
              </button>
            </>
          ) : <Spinner label="Connecting" />}
          <button className={btn.small} onClick={onReset} disabled={busy}><Icon name="refresh" className="h-3.5 w-3.5" /> Reset demo</button>
        </div>
      </div>
    </header>
  )
}

function ActivityLog({ refreshKey }) {
  const log = usePolling(() => getAuditLog(15), 5000, refreshKey)
  const label = (e) => {
    const d = e.details || {}
    switch (e.event_type) {
      case 'AGENT_RUN': return `Agent run #${d.run_id} (${d.mode}): ${d.refused ? 'refused' : `${(d.tools || []).length} tools, ${(d.proposals || []).filter((p) => p.created).length} new proposal(s)`}`
      case 'APPROVAL_APPROVED': return `Proposal #${d.approval_id} approved${d.decision === 'EDIT' ? ' with edits' : ''}: ${(d.documents || []).join(', ')}`
      case 'APPROVAL_REJECTED': return `Proposal #${d.approval_id} rejected (no action taken)`
      case 'APPROVAL_DISPATCHED': return `Proposal #${d.approval_id}: Discord ${d.discord?.status || '-'}, email ${d.email?.status || '-'}`
      case 'FILE_UPLOADED': return `File ${d.file}: ${d.rows_clean} clean, ${d.rows_flagged} flagged`
      case 'ALARM_ACK': return `Alarm #${d.alarm_id} acknowledged`
      case 'STORE_STATUS': return `Store set to ${d.status}`
      case 'DEMO_RESET': return 'Demo data reset'
      case 'TOOL_FAILED': return `Tool ${d.tool} failed: ${d.error}`
      default: return e.event_type.replaceAll('_', ' ').toLowerCase()
    }
  }
  return (
    <Panel title="Activity log" icon="list" actions={<a className={btn.small} href={apiUrl('/api/audit-log.csv')}>Export CSV</a>}>
      {log.loading && !log.data && <Spinner />}
      {log.error && <ErrorNote>{log.error}</ErrorNote>}
      {log.data?.length === 0 && <Empty>No activity yet.</Empty>}
      <ul className="divide-y divide-slate-100 text-sm">
        {(log.data || []).map((e) => (
          <li key={e.id} className="flex gap-3 py-2">
            <span className="w-28 shrink-0 text-xs text-slate-500">{fmtTime(e.created_at)}</span>
            <span className="text-slate-700">{label(e)}</span>
          </li>
        ))}
      </ul>
    </Panel>
  )
}

export default function App() {
  const [key, setKey] = useState(0)
  const bump = () => setKey((k) => k + 1)
  const health = usePolling(getHealth, 5000, key)
  const approvals = usePolling(getApprovals, 4000, key)
  const runs = usePolling(() => getRuns(1), 6000, key)
  const [lastRun, setLastRun] = useState(null)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState(null)

  const rows = approvals.data || []
  const pending = rows.filter((r) => r.status === 'PENDING_APPROVAL')
  const decided = rows.filter((r) => r.status !== 'PENDING_APPROVAL')
    .sort((a, b) => String(b.decided_at).localeCompare(String(a.decided_at))).slice(0, 4)
  const run = lastRun || runs.data?.[0]

  async function guarded(fn, ok) {
    setBusy(true); setNotice(null)
    try { await fn(); if (ok) setNotice(ok); setLastRun(null); bump() } catch (e) { setNotice(e.message) } finally { setBusy(false) }
  }

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <TopBar health={health.data} error={health.error} busy={busy}
        onStore={(s) => guarded(() => setStore(s))}
        onReset={() => window.confirm('Reset the demo? This clears proposals, decisions and audit results and regenerates the synthetic data. Old PDFs are archived.') &&
          guarded(resetDemo, 'Demo reset: clean seeded state restored.')} />

      <main className="mx-auto max-w-7xl space-y-6 px-4 py-6 sm:px-6">
        {health.error && <ErrorNote>{health.error}</ErrorNote>}
        {notice && <p className="rounded-lg bg-white px-4 py-2 text-sm text-slate-700 shadow-sm" role="status">{notice}</p>}

        <GoalBox onRan={(r) => { setLastRun(r); bump() }} />
        {run?.refused && (
          <div className="flex items-start gap-3 rounded-2xl border border-slate-300 bg-white p-4 text-sm text-slate-800" role="alert">
            <Icon name="shield" className="mt-0.5 h-5 w-5 text-slate-600" />
            <div><b>Goal refused.</b> {run.summary}</div>
          </div>
        )}
        {run && !run.refused && (
          <div className="flex flex-wrap items-center gap-2 rounded-2xl bg-teal-50 px-4 py-3 text-sm text-teal-900">
            {modeBadge(run.mode, run.mode_detail)} <span dir="auto">{run.summary}</span>
          </div>
        )}

        <div className="grid gap-6 lg:grid-cols-5">
          <div className="min-w-0 space-y-4 lg:col-span-3">
            <Panel title={`Approval queue (${pending.length} waiting)`} icon="check" id="approvals">
              {approvals.loading && !approvals.data && <Spinner />}
              {approvals.error && <ErrorNote>{approvals.error}</ErrorNote>}
              {approvals.data && pending.length === 0 && (
                <Empty icon="check">Nothing waiting for approval. Run the agent with a goal, or simulate a fridge failure.</Empty>
              )}
              <div className="space-y-4">
                {pending.map((r) => <ProposalCard key={r.id} row={r} onDone={bump} />)}
              </div>
            </Panel>
            {decided.length > 0 && (
              <Panel title="Recent decisions" icon="file">
                <div className="space-y-4">{decided.map((r) => <ProposalCard key={r.id} row={r} onDone={bump} />)}</div>
              </Panel>
            )}
          </div>
          <div className="min-w-0 space-y-6 lg:col-span-2">
            <TelemetryPanel health={health.data} refreshKey={key} onChange={bump} />
            <Panel title="Agent trace" icon="bolt" id="trace">
              {runs.error && !run ? <ErrorNote>{runs.error}</ErrorNote> : <AgentTrace run={run} />}
            </Panel>
          </div>
        </div>

        <div className="grid gap-6 lg:grid-cols-5">
          <div className="min-w-0 lg:col-span-3"><FlaggedRows refreshKey={key} onChange={bump} /></div>
          <div className="min-w-0 lg:col-span-2"><ActivityLog refreshKey={key} /></div>
        </div>

        {health.data?.patient_chat_enabled && <PatientKiosk />}

        <footer className="pb-6 text-center text-xs text-slate-500">
          All data is synthetic (seed 42). Sensor readings are {health.data?.sensor_mode === 'serial' ? 'from the Arduino' : 'simulated'}.
          Every document, stock change and message happens only after a pharmacist approves. Times shown in Asia/Amman.
        </footer>
      </main>
    </div>
  )
}
