import { useState } from 'react'
import { patientChat } from '../api'
import { Panel, btn } from './ui'

// Legacy prototype feature, outside the project scope. Only shown when the backend has ENABLE_PATIENT_CHAT=true.
export default function PatientKiosk() {
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [messages, setMessages] = useState([])

  async function send(e) {
    e.preventDefault()
    const msg = input.trim()
    if (!msg || busy) return
    setInput('')
    setMessages((m) => [...m, { role: 'user', text: msg }])
    setBusy(true)
    try {
      const res = await patientChat(msg)
      setMessages((m) => [...m, { role: 'assistant', text: res.reply, blocked: res.blocked_medical }])
    } catch (ex) {
      setMessages((m) => [...m, { role: 'assistant', text: ex.message }])
    } finally {
      setBusy(false)
    }
  }

  return (
    <Panel title="Patient kiosk (legacy prototype, outside project scope)" icon="shield">
      <div className="max-h-72 space-y-2 overflow-y-auto text-sm">
        {messages.map((m, i) => (
          <p key={i} dir="auto" className={`rounded-lg p-2 ${m.role === 'user' ? 'ml-10 bg-slate-800 text-white' : m.blocked ? 'mr-10 bg-red-50 text-red-900' : 'mr-10 bg-slate-100'}`}>{m.text}</p>
        ))}
      </div>
      <form onSubmit={send} className="mt-3 flex gap-2">
        <input value={input} onChange={(e) => setInput(e.target.value)} dir="auto" aria-label="Message"
          className="flex-1 rounded-lg border border-slate-300 px-3 py-2 text-sm" placeholder="Stock availability question..." />
        <button className={btn.primary} disabled={busy}>Send</button>
      </form>
    </Panel>
  )
}
