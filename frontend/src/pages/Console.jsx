import { useEffect, useRef, useState } from 'react'
import { api } from '../api/client'
import { CallStatus, ErrorNote, RecommendationStamp, scoreColor } from '../components/ui'

const HINTS = [
  "what's waiting on me?",
  'rank candidates for Production Supervisor',
  'show my open roles',
  'set up an interview with Ramesh',
]

const GREETING = {
  who: 'system',
  message:
    "Ask me about your roles and candidates in plain English. I'll answer read-only " +
    'questions straight away. Anything that would contact a candidate, I hand back ' +
    'to you to confirm first.',
}

export default function Console() {
  const [thread, setThread] = useState([GREETING])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [calls, setCalls] = useState([])
  const [error, setError] = useState('')
  const endRef = useRef(null)

  // Poll for call activity. Real-time streaming would need a websocket and a
  // provider that streams partial transcripts; polling covers the same need
  // for a v1 without that complexity.
  useEffect(() => {
    let alive = true
    const load = async () => {
      try {
        const data = await api.activity()
        if (alive) setCalls(data)
      } catch {
        /* activity is supplementary; a failure here must not break the console */
      }
    }
    load()
    const id = setInterval(load, 5000)
    return () => { alive = false; clearInterval(id) }
  }, [])

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [thread])

  async function send(text) {
    const trimmed = text.trim()
    if (!trimmed || busy) return
    setThread((t) => [...t, { who: 'you', text: trimmed }])
    setInput('')
    setBusy(true)
    setError('')
    try {
      const res = await api.command(trimmed)
      setThread((t) => [...t, { who: 'system', ...res }])
    } catch (e) {
      setThread((t) => [...t, { who: 'system', message: e.message, failed: true }])
    } finally {
      setBusy(false)
    }
  }

  const live = calls.filter((c) => c.status === 'in_progress')
  const past = calls.filter((c) => c.status !== 'in_progress')

  return (
    <div className="console-wrap">
      <div className="head">
        <h1>Console</h1>
        <p>Ask in plain English. Actions that reach a candidate need your confirmation.</p>
      </div>

      <div className="thread">
        <ErrorNote message={error} />

        {live.length > 0 && (
          <div className="card waiting" style={{ maxWidth: 760 }}>
            <div className="spread">
              <strong style={{ fontFamily: 'var(--display)' }}>Calls in progress</strong>
              <span className="id">{live.length} active</span>
            </div>
            {live.map((c) => (
              <div key={c.session_id} className="spread" style={{ marginTop: 10 }}>
                <span>{c.candidate_name}</span>
                <CallStatus status={c.status} />
              </div>
            ))}
          </div>
        )}

        {thread.map((turn, i) =>
          turn.who === 'you' ? (
            <div key={i} className="turn">
              <div className="turn-you">{turn.text}</div>
            </div>
          ) : (
            <div key={i} className="turn">
              <div className="turn-sys">
                {turn.restated && <div className="restated">Understood as: {turn.restated}</div>}
                <div style={turn.failed ? { color: 'var(--halt)' } : undefined}>
                  {turn.message}
                </div>

                {turn.needs_confirmation && <ConfirmCard item={turn.data?.[0]} />}

                {!turn.needs_confirmation && turn.data?.length > 0 && (
                  <div className="result-list">
                    {turn.data.map((row) => (
                      <ResultRow key={row.id} row={row} />
                    ))}
                  </div>
                )}
              </div>
            </div>
          )
        )}
        <div ref={endRef} />
      </div>

      {past.length > 0 && <PastCalls calls={past} />}

      <div className="composer">
        <div className="hints">
          {HINTS.map((h) => (
            <button key={h} className="hint" onClick={() => send(h)} disabled={busy}>
              {h}
            </button>
          ))}
        </div>
        <form onSubmit={(e) => { e.preventDefault(); send(input) }}>
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Ask about your roles, candidates, or what needs deciding"
            aria-label="Command input"
            disabled={busy}
          />
          <button className="btn primary" type="submit" disabled={busy || !input.trim()}>
            {busy ? 'Working' : 'Send'}
          </button>
        </form>
      </div>
    </div>
  )
}

function ResultRow({ row }) {
  return (
    <div className="result-row">
      {typeof row.score === 'number' && (
        <span className="score" style={{ color: scoreColor(row.score), fontSize: 18 }}>
          {row.score}
        </span>
      )}
      <div className="stack" style={{ flex: 1 }}>
        <span>{row.name || row.title || row.subject || row.id}</span>
        {row.reasoning && <span className="muted small">{row.reasoning}</span>}
      </div>
      {row.recommendation && <RecommendationStamp value={row.recommendation} />}
    </div>
  )
}

/* The console never dials from a prompt. It restates the action and waits. */
function ConfirmCard({ item }) {
  const [phone, setPhone] = useState(item?.phone || '')
  const [state, setState] = useState('idle')
  const [note, setNote] = useState('')

  if (!item) return null

  async function confirm() {
    setState('working')
    try {
      const session = await api.createInterview(item.id, { phone_number: phone })
      setState('done')
      setNote(
        `Interview prepared for ${item.name} with ${session.questions.length} questions. ` +
          'It is held at "needs consent" — record their consent before dialling.'
      )
    } catch (e) {
      setState('idle')
      setNote(e.message)
    }
  }

  if (state === 'done') {
    return (
      <div className="confirm-card">
        <p style={{ margin: 0 }}>{note}</p>
      </div>
    )
  }

  return (
    <div className="confirm-card">
      <p>
        <strong>{item.name}</strong> will be contacted. Nothing happens until you confirm.
      </p>
      <div className="form-row">
        <label htmlFor="cf-phone">Phone number</label>
        <input
          id="cf-phone"
          className="field"
          value={phone}
          onChange={(e) => setPhone(e.target.value)}
          placeholder="+91…"
        />
      </div>
      {note && <div className="err">{note}</div>}
      <div className="row">
        <button
          className="btn go"
          onClick={confirm}
          disabled={state === 'working' || phone.trim().length < 6}
        >
          {state === 'working' ? 'Preparing' : 'Prepare interview'}
        </button>
        <span className="muted small">Consent is still required before any call.</span>
      </div>
    </div>
  )
}

function PastCalls({ calls }) {
  const [open, setOpen] = useState(null)
  return (
    <div style={{ borderTop: '1px solid var(--line)', padding: '16px 34px', maxHeight: 260, overflowY: 'auto' }}>
      <div className="spread" style={{ marginBottom: 10 }}>
        <strong style={{ fontFamily: 'var(--display)', fontSize: 14 }}>Previous calls</strong>
        <span className="id">{calls.length}</span>
      </div>
      {calls.map((c) => (
        <div key={c.session_id} className="card" style={{ marginBottom: 8, padding: '11px 14px' }}>
          <div className="spread">
            <div className="row">
              <span>{c.candidate_name}</span>
              <CallStatus status={c.status} />
              {c.report && <RecommendationStamp value={c.report.recommendation} />}
            </div>
            <div className="row">
              {c.duration_seconds > 0 && (
                <span className="id">{Math.round(c.duration_seconds / 60)} min</span>
              )}
              {c.transcript && (
                <button
                  className="btn sm"
                  onClick={() => setOpen(open === c.session_id ? null : c.session_id)}
                >
                  {open === c.session_id ? 'Hide' : 'Transcript'}
                </button>
              )}
            </div>
          </div>
          {open === c.session_id && <div className="transcript">{c.transcript}</div>}
        </div>
      ))}
    </div>
  )
}
