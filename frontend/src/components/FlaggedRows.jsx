import { useRef, useState } from 'react'
import { fmtTime, getFiles, getFlagged, uploadFile } from '../api'
import { usePolling } from '../usePolling'
import { Badge, Empty, ErrorNote, Icon, Panel, Spinner, btn } from './ui'

// Data Audit: upload any CSV/JSON export, see clean vs flagged rows. Flagged rows are never imported or guessed.
export default function FlaggedRows({ refreshKey, onChange }) {
  const flagged = usePolling(getFlagged, 6000, refreshKey)
  const files = usePolling(getFiles, 6000, refreshKey)
  const [location, setLocation] = useState('')
  const [busy, setBusy] = useState(false)
  const [last, setLast] = useState(null)
  const [err, setErr] = useState(null)
  const input = useRef(null)

  async function onFile(e) {
    const f = e.target.files?.[0]
    e.target.value = ''
    if (!f) return
    setBusy(true); setErr(null); setLast(null)
    try {
      const text = await f.text()
      const res = await uploadFile(f.name, text, location || null)
      setLast(res)
      flagged.refresh(); files.refresh(); onChange?.()
    } catch (ex) {
      setErr(ex.message)
    } finally {
      setBusy(false)
    }
  }

  const rows = flagged.data || []
  return (
    <Panel title="Data audit" icon="flag" id="data-audit"
      actions={<Badge tone={rows.length ? 'amber' : 'green'} icon={rows.length ? 'flag' : 'check'}>{rows.length} row(s) need a human</Badge>}>
      <div className="flex flex-wrap items-end gap-3 rounded-xl bg-slate-50 p-4">
        <div className="min-w-[220px] flex-1">
          <p className="text-sm font-semibold text-slate-800">Audit a new inventory file</p>
          <p className="text-xs text-slate-500">Any CSV or JSON export. Clean rows are imported; anything unclear is flagged, never guessed.</p>
        </div>
        <label className="text-xs font-medium text-slate-600">
          Branch (if the file does not say)
          <select value={location} onChange={(e) => setLocation(e.target.value)}
            className="mt-1 block rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-sm">
            <option value="">Detect from file</option>
            <option>WH-MAIN</option><option>BR-1</option><option>BR-2</option>
          </select>
        </label>
        <input ref={input} type="file" accept=".csv,.json,.tsv,.txt" className="hidden" onChange={onFile} aria-label="Choose inventory file" />
        <button className={btn.primary} disabled={busy} onClick={() => input.current?.click()}>
          <Icon name="upload" /> {busy ? 'Auditing...' : 'Upload file'}
        </button>
      </div>

      {err && <div className="mt-3"><ErrorNote>{err}</ErrorNote></div>}
      {last && (
        <div className="mt-3 rounded-xl border border-slate-200 p-3 text-sm" role="status">
          <b>{last.file}</b>:{' '}
          {last.status === 'ALREADY_AUDITED' ? 'this exact file was already audited.' :
            last.status === 'UNREADABLE' ? `could not be read (${last.error}).` :
              <>{last.rows_total} rows · <span className="text-emerald-700">{last.rows_clean} clean (imported)</span> ·{' '}
                <span className="text-amber-800">{last.rows_flagged} flagged</span>
                {last.rows_no_batch ? <span className="text-amber-800"> · {last.rows_no_batch} imported without a batch number (marked NO-BATCH)</span> : ''}
                {last.ignored_columns?.length ? ` · ignored columns: ${last.ignored_columns.join(', ')}` : ''}
                {last.location ? ` · branch ${last.location}` : ''}. Run the agent to plan on the new data.</>}
        </div>
      )}

      {files.data?.length > 0 && (
        <div className="mt-4 flex flex-wrap gap-2 text-xs">
          {files.data.map((f) => (
            <span key={f.id} className="rounded-full bg-slate-100 px-3 py-1 text-slate-700">
              {f.file_name} · {f.rows_clean}/{f.rows_total} clean{f.rows_flagged ? ` · ${f.rows_flagged} flagged` : ''}
            </span>
          ))}
        </div>
      )}

      <div className="mt-4">
        {flagged.loading && !flagged.data && <Spinner />}
        {flagged.error && <ErrorNote>{flagged.error}</ErrorNote>}
        {flagged.data && rows.length === 0 && (
          <Empty icon="check">No flagged rows. Run the agent (it audits the branch files first) or upload a file.</Empty>
        )}
        {rows.length > 0 && (
          <div className="max-h-96 overflow-auto rounded-xl border border-slate-200">
            <table className="w-full min-w-[640px] text-sm">
              <thead className="sticky top-0 bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
                <tr><th className="px-3 py-2">File / row</th><th className="px-3 py-2">Why it was flagged</th><th className="px-3 py-2">Raw values</th></tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id} className="border-t border-slate-100 align-top">
                    <td className="whitespace-nowrap px-3 py-2"><b>{r.file_name}</b><div className="text-xs text-slate-500">row {r.row_number} · {fmtTime(r.created_at)}</div></td>
                    <td className="px-3 py-2 text-amber-900">{r.reasons.split('; ').map((x) => <div key={x}>• {x}</div>)}</td>
                    <td className="px-3 py-2">
                      <dl className="grid max-w-xs grid-cols-[auto_1fr] gap-x-2 text-xs">
                        {Object.entries(r.raw || {}).filter(([k]) => !k.startsWith('_')).map(([k, v]) => (
                          <div key={k} className="contents">
                            <dt className="text-slate-500">{k}</dt>
                            <dd className="break-all text-slate-800">{v === null || String(v).trim() === '' ? <i className="text-amber-700">(blank)</i> : String(v)}</dd>
                          </div>
                        ))}
                      </dl>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </Panel>
  )
}
