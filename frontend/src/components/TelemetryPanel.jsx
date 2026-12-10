import { useState } from 'react'
import { ackAlarm, fmtTime, getColdChain, getSensors, jod, pollArduino, simulateSensor } from '../api'
import { usePolling } from '../usePolling'
import { Badge, ErrorNote, Icon, Panel, Spinner, btn } from './ui'

const RANGE = { fridge: { lo: 2, hi: 8, label: 'Safe 2–8 °C', min: 0, max: 14 }, room: { lo: null, hi: 25, label: 'Safe ≤ 25 °C', min: 15, max: 32 } }

function Sparkline({ values, zone }) {
  const r = RANGE[zone]
  const w = 220, h = 48
  if (values.length < 2) return <div className="h-12" />
  const y = (v) => h - ((Math.min(Math.max(v, r.min), r.max) - r.min) / (r.max - r.min)) * h
  const x = (i) => (i / (values.length - 1)) * w
  const pts = values.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' ')
  const bandTop = y(r.hi), bandBottom = r.lo === null ? h : y(r.lo)
  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="h-12 w-full" role="img" aria-label={`${zone} temperature trend`}>
      <rect x="0" y={bandTop} width={w} height={bandBottom - bandTop} className="fill-emerald-50" />
      <line x1="0" x2={w} y1={bandTop} y2={bandTop} className="stroke-emerald-300" strokeDasharray="3 3" />
      <polyline points={pts} fill="none" className="stroke-slate-700" strokeWidth="2" strokeLinejoin="round" />
      <circle cx={x(values.length - 1)} cy={y(values[values.length - 1])} r="3" className="fill-slate-900" />
    </svg>
  )
}

const STATUS = {
  OK: { tone: 'green', icon: 'check', text: 'In range' },
  EXCURSION: { tone: 'amber', icon: 'alert', text: 'Short excursion' },
  BREACH: { tone: 'red', icon: 'alert', text: 'Sustained breach' },
  NO_DATA: { tone: 'gray', icon: 'clock', text: 'No data' },
}

function ZoneTile({ zone, ev, series }) {
  const s = STATUS[ev?.status] || STATUS.NO_DATA
  const breach = ev?.status === 'BREACH'
  return (
    <div className={`rounded-xl border p-4 ${breach ? 'border-red-300 bg-red-50/60' : 'border-slate-200'}`}>
      <div className="flex items-center justify-between">
        <span className="text-sm font-semibold capitalize text-slate-700">{zone}</span>
        <Badge tone={s.tone} icon={s.icon}>{s.text}</Badge>
      </div>
      <div className={`mt-1 text-4xl font-bold tabular-nums ${breach ? 'text-red-700' : 'text-slate-900'}`}>
        {ev?.latest_temp_c != null ? ev.latest_temp_c.toFixed(1) : '--'}<span className="text-xl font-semibold text-slate-500"> °C</span>
      </div>
      <div className="text-xs text-slate-500">{RANGE[zone].label}</div>
      <Sparkline values={series} zone={zone} />
      {ev?.reason && <p className="mt-1 text-xs text-slate-600">{ev.reason}</p>}
    </div>
  )
}

export default function ColdChainPanel({ health, refreshKey, onChange }) {
  const cc = usePolling(getColdChain, 3000, refreshKey)
  const sensors = usePolling(() => getSensors(80), 3000, refreshKey)
  const [busy, setBusy] = useState(null)
  const [msg, setMsg] = useState(null)
  const serial = health?.sensor_mode === 'serial'

  async function act(label, fn) {
    setBusy(label); setMsg(null)
    try {
      const r = await fn()
      if (r?.proposals_created?.some((p) => p.created)) setMsg('Quarantine proposal added to the approval queue.')
      cc.refresh(); sensors.refresh(); onChange?.()
    } catch (e) {
      setMsg(e.message)
    } finally {
      setBusy(null)
    }
  }

  const series = (zone) => (sensors.data || []).filter((r) => r.zone === zone).slice(0, 24).map((r) => Number(r.temp_c)).reverse()
  const alarms = cc.data?.active_alarms || []
  const latestSource = (sensors.data || [])[0]?.source_mode

  return (
    <Panel title="Cold-chain monitor" icon="thermo" id="cold-chain"
      actions={<Badge tone={serial ? 'blue' : 'gray'} icon="bolt">Source: {serial ? 'Arduino (serial)' : 'Simulator'}</Badge>}>
      {cc.loading && !cc.data && <Spinner />}
      {cc.error && <ErrorNote>{cc.error}</ErrorNote>}

      {alarms.map((a) => (
        <div key={a.id} className="mb-4 rounded-xl border-2 border-red-600 bg-red-50 p-4 text-red-900" role="alert">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-base font-bold"><Icon name="alert" className="h-5 w-5" />
              Cooling breach: {a.zone} at {a.location}</div>
            <button className={btn.danger} disabled={!!busy} onClick={() => act('ack', () => ackAlarm(a.id))}>Acknowledge alarm</button>
          </div>
          <p className="mt-1 text-sm">
            {a.details?.duration_min} min out of range ({(a.details?.trajectory_c || []).map((t) => t.toFixed(1)).join(' → ')} °C) ·{' '}
            {(a.details?.jod_at_risk ?? 0) > 0 ? `${jod(a.details.jod_at_risk)} at risk` : 'no stock recorded in this zone'} ·{' '}
            {a.tier === 'TIER_2_REMOTE' ? 'Remote alert (store closed / not acknowledged)' : 'Local buzzer (store open)'} · since {fmtTime(a.created_at)}
          </p>
        </div>
      ))}

      <div className="grid gap-3 sm:grid-cols-2">
        <ZoneTile zone="fridge" ev={cc.data?.zones?.fridge} series={series('fridge')} />
        <ZoneTile zone="room" ev={cc.data?.zones?.room} series={series('room')} />
      </div>
      <p className="mt-2 text-xs text-slate-500">
        Latest readings: {latestSource === 'serial' ? 'Arduino sensor' : latestSource === 'simulated' ? 'simulated (no hardware)' : latestSource || '-'}.
        A breach needs 3 readings over 10 minutes; shorter spikes are treated as door blips.
      </p>

      <div className="mt-4 flex flex-wrap gap-2">
        <button className={btn.danger} disabled={!!busy} onClick={() => act('breach', () => simulateSensor('fridge', 'breach'))}>
          <Icon name="thermo" /> {busy === 'breach' ? 'Simulating...' : 'Simulate fridge failure'}
        </button>
        <button className={btn.outline} disabled={!!busy} onClick={() => act('blip', () => simulateSensor('fridge', 'door_blip'))}>Simulate door blip</button>
        <button className={btn.outline} disabled={!!busy} onClick={() => act('normal', () => simulateSensor('fridge', 'normal'))}>Fridge back to normal</button>
        {serial && <button className={btn.secondary} disabled={!!busy} onClick={() => act('poll', pollArduino)}>Read Arduino now</button>}
      </div>
      {msg && <p className="mt-2 text-sm text-slate-700" role="status">{msg}</p>}
    </Panel>
  )
}
