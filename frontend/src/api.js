// All backend calls. The base URL comes from VITE_API_URL (default http://localhost:8000).
export const API_BASE = (import.meta.env.VITE_API_URL || 'http://localhost:8000').replace(/\/$/, '')

export const apiUrl = (path) => `${API_BASE}${path}`

async function request(path, { method = 'GET', body } = {}) {
  let res
  try {
    res = await fetch(apiUrl(path), {
      method,
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    })
  } catch {
    throw new Error(`Cannot reach the backend at ${API_BASE}. Is it running? (run.bat / run.sh)`)
  }
  if (!res.ok) {
    let detail = res.statusText
    try {
      const data = await res.json()
      detail = typeof data.detail === 'string' ? data.detail
        : data.detail?.message || JSON.stringify(data.detail ?? data)
    } catch {
      /* keep statusText */
    }
    throw new Error(`${res.status}: ${detail}`)
  }
  return res.json()
}

export const getHealth = () => request('/health')
export const runAgent = (goal) => request('/api/agent/run', { method: 'POST', body: { goal_text: goal } })
export const getRuns = (limit = 1) => request(`/api/agent/runs?limit=${limit}`)
export const getApprovals = () => request('/api/approvals')
export const decide = (id, decision, editedPayload = null, note = null, overrideMinimum = false) =>
  request(`/api/approvals/${id}/decision`, {
    method: 'POST',
    body: { decision, ...(editedPayload ? { edited_payload: editedPayload } : {}), ...(note ? { note } : {}),
      ...(overrideMinimum ? { override_minimum: true } : {}) },
  })
export const getColdChain = () => request('/api/cold-chain/status')
export const getSensors = (limit = 80) => request(`/api/sensors/latest?limit=${limit}`)
export const simulateSensor = (zone, scenario) => request('/api/sensor/simulate', { method: 'POST', body: { zone, scenario } })
export const pollArduino = () => request('/api/sensor/poll', { method: 'POST', body: { samples: 3 } })
export const ackAlarm = (id) => request(`/api/alarms/${id}/ack`, { method: 'POST' })
export const setStore = (status) => request('/api/store', { method: 'POST', body: { status } })
export const getFlagged = () => request('/api/flagged-rows')
export const getFiles = () => request('/api/ingest/files')
export const uploadFile = (filename, content, location) =>
  request('/api/ingest/upload', { method: 'POST', body: { filename, content, ...(location ? { location } : {}) } })
export const getAuditLog = (limit = 25) => request(`/api/audit-log?limit=${limit}`)
export const resetDemo = () => request('/api/demo/reset', { method: 'POST' })
export const patientChat = (message) => request('/api/patient/chat', { method: 'POST', body: { message } })

const AMMAN = { timeZone: 'Asia/Amman', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }

// Timestamps are stored in UTC and shown in Amman time.
export function fmtTime(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('en-GB', AMMAN)
}

export const jod = (v) => `${Number(v || 0).toFixed(2)} JOD`
