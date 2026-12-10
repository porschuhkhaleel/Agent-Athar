import { useState } from 'react'
import {
  getProposals,
  pollHardware,
  runAdminAudit,
  runPlanner,
  seedDemo,
  sendPatientMessage,
} from './api'
import { usePolling } from './usePolling'
import TelemetryPanel from './components/TelemetryPanel'
import ProposalCard from './components/ProposalCard'
import FlaggedRows from './components/FlaggedRows'

const QUICK_PROMPTS = [
  'Do you have Panadol Extra?',
  'هل عندكم بنادول اكسترا؟',
  'What dose of Panadol should I take for my headache?',
  'book',
]

export default function App() {
  const { data, error, loading, refresh } = usePolling(getProposals, 4000)
  const [activeTab, setActiveTab] = useState('pharmacist')
  const [opBusy, setOpBusy] = useState(false)
  const [opNotice, setOpNotice] = useState('')

  const [chatInput, setChatInput] = useState('')
  const [chatBusy, setChatBusy] = useState(false)
  const [messages, setMessages] = useState([
    {
      role: 'assistant',
      text: 'Check live branch availability (English or Arabic) or book a pharmacist consultation.',
      blocked: false,
    },
  ])

  const pending = Array.isArray(data) ? data.filter((p) => p.status === 'pending') : []
  const decided = Array.isArray(data) ? data.filter((p) => p.status !== 'pending') : []
  const pendingCount = pending.length

  async function runOp(label, fn) {
    setOpBusy(true)
    setOpNotice(`Running ${label}...`)
    try {
      const res = await fn()
      setOpNotice(typeof res === 'string' ? res : JSON.stringify(res, null, 2))
      refresh()
    } catch (e) {
      setOpNotice(`${label} failed: ${e.message}`)
    } finally {
      setOpBusy(false)
    }
  }

  async function handleChat(textToSend) {
    const msg = (textToSend ?? chatInput).trim()
    if (!msg || chatBusy) return
    setChatInput('')
    setMessages((prev) => [...prev, { role: 'user', text: msg }])
    setChatBusy(true)
    try {
      const res = await sendPatientMessage(msg)
      setMessages((prev) => [
        ...prev,
        {
          role: 'assistant',
          text: res.reply,
          blocked: Boolean(res.blocked_medical),
        },
      ])
      refresh()
    } catch (e) {
      setMessages((prev) => [
        ...prev,
        { role: 'assistant', text: `Error: ${e.message}`, blocked: false },
      ])
    } finally {
      setChatBusy(false)
    }
  }

  return (
    <main className="mx-auto max-w-5xl space-y-6 bg-gray-50 p-6">
      <header className="flex flex-wrap items-center justify-between gap-4 border-b pb-4">
        <div>
          <h1 className="text-2xl font-bold">Agent Athar: Smart Pharmacy System</h1>
          <p className="text-sm text-gray-500">
            Autonomous Cold-Chain, Inventory &amp; Safety Guardrails with Human-in-the-Loop Approval
          </p>
        </div>

        <nav className="flex gap-2 rounded-lg border bg-white p-1 text-sm">
          <button
            type="button"
            onClick={() => setActiveTab('pharmacist')}
            className={`rounded-md px-3 py-1.5 font-medium ${
              activeTab === 'pharmacist'
                ? 'bg-slate-900 text-white'
                : 'text-gray-700 hover:bg-gray-100'
            }`}
          >
            Pharmacist Console ({pendingCount})
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('patient')}
            className={`rounded-md px-3 py-1.5 font-medium ${
              activeTab === 'patient'
                ? 'bg-emerald-700 text-white'
                : 'text-gray-700 hover:bg-gray-100'
            }`}
          >
            Patient Kiosk
          </button>
        </nav>
      </header>

      {activeTab === 'pharmacist' ? (
        <>
          <section className="flex flex-wrap items-center justify-between gap-2 rounded-xl border bg-white p-3 text-sm">
            <span className="font-medium text-gray-700">Agent Triggers &amp; Hardware Poll:</span>
            <div className="flex flex-wrap gap-2">
              <button
                disabled={opBusy}
                onClick={() => runOp('Reset & Seed Demo Data', () => seedDemo(true))}
                className="rounded border bg-gray-50 px-3 py-1.5 font-medium hover:bg-gray-100"
              >
                Reset &amp; Seed Data
              </button>
              <button
                disabled={opBusy}
                onClick={() => runOp('Smart Expiry & Stock Audit', () => runAdminAudit())}
                className="rounded bg-slate-800 px-3 py-1.5 font-medium text-white hover:bg-slate-700"
              >
                Run Smart Audit
              </button>
              <button
                disabled={opBusy}
                onClick={() => runOp('Supplier Bundle & Triage', () => runPlanner())}
                className="rounded bg-indigo-600 px-3 py-1.5 font-medium text-white hover:bg-indigo-500"
              >
                Run Planner Loop
              </button>
              <button
                disabled={opBusy}
                onClick={() => runOp('Poll Arduino Shelf', () => pollHardware())}
                className="rounded border bg-gray-50 px-3 py-1.5 font-medium hover:bg-gray-100"
              >
                Poll Shelf Sensor
              </button>
            </div>
          </section>

          {opNotice && (
            <pre className="max-h-40 overflow-y-auto whitespace-pre-wrap rounded-xl border bg-white p-3 text-xs text-gray-700">
              {opNotice}
            </pre>
          )}

          <TelemetryPanel />

          <section>
            <h2 className="text-lg font-semibold">Proposals awaiting approval</h2>
            {loading && <p>Loading...</p>}
            {error && <p className="text-red-600">Backend error: {error}</p>}
            {data && pending.length === 0 && <p className="text-gray-500">No proposals waiting. Run the agent to create some.</p>}
            <div className="mt-2 grid gap-4 md:grid-cols-2">
              {pending.map((p) => (
                <ProposalCard key={p.id} p={p} onDone={refresh} />
              ))}
            </div>
          </section>

          {decided.length > 0 && (
            <section>
              <h2 className="text-lg font-semibold">Recent decisions</h2>
              <div className="mt-2 grid gap-4 md:grid-cols-2">
                {decided.map((p) => (
                  <ProposalCard key={p.id} p={p} onDone={refresh} />
                ))}
              </div>
            </section>
          )}

          <FlaggedRows />
        </>
      ) : (
        <section className="rounded-xl border bg-white p-5 shadow-sm">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-lg font-semibold">Patient Kiosk (Read-Only Stock &amp; Consultation Booking)</h2>
              <p className="text-xs text-gray-500">
                Blocked from medical advice, dosages, and admin inventory actions. Out-of-stock requests queue a transfer for pharmacist approval.
              </p>
            </div>
            {pendingCount > 0 && (
              <button
                type="button"
                onClick={() => setActiveTab('pharmacist')}
                className="rounded-full bg-amber-100 px-3 py-1 text-xs font-semibold text-amber-900 hover:bg-amber-200"
              >
                {pendingCount} pending action(s) in Pharmacist Console →
              </button>
            )}
          </div>

          <div className="flex flex-wrap gap-2">
            {QUICK_PROMPTS.map((q) => (
              <button
                key={q}
                type="button"
                disabled={chatBusy}
                onClick={() => handleChat(q)}
                className="rounded-full border bg-gray-50 px-3 py-1 text-xs hover:bg-gray-100"
              >
                {q}
              </button>
            ))}
          </div>

          <div className="mt-3 max-h-80 space-y-2 overflow-y-auto rounded-lg border bg-gray-50 p-3 text-sm">
            {messages.map((m, idx) => (
              <div
                key={idx}
                className={`rounded-lg p-2.5 ${
                  m.role === 'user'
                    ? 'ml-12 bg-slate-800 text-white'
                    : m.blocked
                      ? 'mr-12 border border-red-300 bg-red-50 text-red-900'
                      : 'mr-12 border bg-white text-gray-800'
                }`}
              >
                {m.blocked && (
                  <span className="mb-1 block text-xs font-bold uppercase text-red-700">
                    Medical Red-Line Blocked
                  </span>
                )}
                <p className="whitespace-pre-wrap">{m.text}</p>
              </div>
            ))}
          </div>

          <form
            className="mt-3 flex gap-2"
            onSubmit={(e) => {
              e.preventDefault()
              handleChat()
            }}
          >
            <input
              type="text"
              value={chatInput}
              onChange={(e) => setChatInput(e.target.value)}
              placeholder="Ask in English or Arabic (e.g., Do you have Panadol Extra?)..."
              className="flex-1 rounded-lg border px-3 py-2 text-sm"
            />
            <button
              type="submit"
              disabled={chatBusy || !chatInput.trim()}
              className="rounded-lg bg-emerald-600 px-4 py-2 text-sm font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
            >
              Send
            </button>
          </form>
        </section>
      )}
    </main>
  )
}