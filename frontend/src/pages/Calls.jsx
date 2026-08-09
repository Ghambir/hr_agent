import { useEffect, useRef, useState } from 'react'
import { api, tokens, wsUrl } from '../api/client'
import {
  CallStatus, Empty, ErrorNote, Loading, RecommendationStamp, scoreColor,
} from '../components/ui'

export default function Calls() {
  const [calls, setCalls] = useState(null)
  const [err, setErr] = useState('')
  const [provider, setProvider] = useState(null)

  const load = () => api.activity().then(setCalls).catch((e) => setErr(e.message))

  useEffect(() => {
    load()
    api.telephony().then((r) => setProvider(r?.provider)).catch(() => {})
    const id = setInterval(load, 5000)
    return () => clearInterval(id)
  }, [])

  const live = calls?.filter((c) => c.status === 'in_progress') || []
  const active = calls?.filter((c) => ['awaiting_consent', 'scheduled'].includes(c.status)) || []
  const done = calls?.filter((c) =>
    ['completed', 'declined', 'no_answer', 'failed'].includes(c.status)) || []

  return (
    <>
      <div className="head">
        <h1>Calls</h1>
        <p>AI phone screens. No call is placed until the candidate has consented.</p>
      </div>
      <div className="body-pad">
        <ErrorNote message={err} />
        {provider === 'stub' && (
          <div className="err" style={{ borderLeftColor: 'var(--beam)', marginBottom: 12 }}>
            <strong>No phone provider configured — using the browser-link flow.</strong>
            <div className="small muted">
              Send each candidate their interview link; they speak with the AI in their own
              browser. No phone bill, no third-party signup required.
            </div>
          </div>
        )}
        {calls === null && <Loading what="Loading calls" />}
        {calls?.length === 0 && (
          <Empty title="No calls yet">
            Open a role, pick a candidate, and set up an AI phone screen.
          </Empty>
        )}

        {live.length > 0 && (
          <>
            <h2>On call now</h2>
            {live.map((c) => <CallCard key={c.session_id} c={c} provider={provider} onChange={load} />)}
          </>
        )}
        {active.length > 0 && (
          <>
            <h2>Waiting to be called</h2>
            {active.map((c) => <CallCard key={c.session_id} c={c} provider={provider} onChange={load} />)}
          </>
        )}
        {done.length > 0 && (
          <>
            <h2>Previous calls</h2>
            {done.map((c) => <CallCard key={c.session_id} c={c} provider={provider} onChange={load} />)}
          </>
        )}
      </div>
    </>
  )
}

function CallCard({ c, provider, onChange }) {
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState('')
  const [showTranscript, setShowTranscript] = useState(false)
  const [paste, setPaste] = useState('')
  const [watching, setWatching] = useState(false)
  // Only surface the phone-dial UI when there's a real telephony provider.
  // Otherwise "Place the call" moves session state without actually dialling,
  // which reads as "not working".
  const phoneMode = provider && provider !== 'stub'

  // Prefer the server-generated URL (uses PUBLIC_APP_URL from backend .env).
  // Fall back to the recruiter's own origin — fine for local demos, useless
  // when the recruiter is on localhost and the candidate is elsewhere.
  const inviteUrl = c.candidate_url
    || (c.candidate_token ? `${window.location.origin}/interview/${c.candidate_token}` : '')
  const isLocalhost = inviteUrl.includes('localhost') || inviteUrl.includes('127.0.0.1')

  async function copyLink() {
    if (!inviteUrl) return
    try {
      await navigator.clipboard.writeText(inviteUrl)
      setNote('Link copied. Send it to the candidate — they open it in any browser.')
    } catch { setNote(inviteUrl) }
  }

  const tone = c.report?.human_decision === 'pending' ? 'waiting'
    : c.status === 'declined' ? 'halted' : 'settled'

  async function act(fn, msg) {
    setBusy(true); setNote('')
    try { await fn(); setNote(msg || ''); onChange() }
    catch (e) { setNote(e.message) }
    finally { setBusy(false) }
  }

  return (
    <div className={`card ${tone}`}>
      <div className="spread">
        <div className="row">
          <strong>{c.candidate_name}</strong>
          <CallStatus status={c.status} />
          {c.report && <RecommendationStamp value={c.report.recommendation} />}
        </div>
        <span className="id">{c.session_id.slice(0, 8)}</span>
      </div>

      {note && <div className="err" style={{ borderLeftColor: 'var(--beam)', marginTop: 12 }}>{note}</div>}

      {c.consent_given && c.consent_method === 'portal' && (
        <div className="err" style={{ borderLeftColor: 'var(--settled)', marginTop: 12 }}>
          <strong>Candidate self-consented via the browser link</strong>
          {c.consent_at && (
            <span className="muted small"> · {new Date(c.consent_at).toLocaleString()}</span>
          )}
        </div>
      )}

      {inviteUrl && ['awaiting_consent', 'scheduled', 'in_progress'].includes(c.status) && (
        <div style={{ marginTop: 12 }}>
          <ShareLink
            url={inviteUrl}
            candidate={c.candidate_name}
            isLocalhost={isLocalhost}
            onCopied={() => setNote('Link copied.')}
          />
        </div>
      )}

      {c.status === 'awaiting_consent' && (
        <div style={{ marginTop: 8 }}>
          <p className="small muted" style={{ marginTop: 8 }}>
            Or, if you already spoke with them and they consented verbally, record it here.
          </p>
          <div className="row">
            <button className="btn go" disabled={busy}
              onClick={() => act(() => api.consent(c.session_id, { consent_given: true, method: 'verbal' }),
                'Consent recorded. You can dial now.')}>
              They consented (verbal)
            </button>
            <button className="btn stop" disabled={busy}
              onClick={() => act(() => api.consent(c.session_id, { consent_given: false, method: 'verbal' }),
                'Marked as declined.')}>
              They declined
            </button>
          </div>
        </div>
      )}

      {['scheduled', 'no_answer', 'failed'].includes(c.status) && c.consent_given && (
        <div style={{ marginTop: 12 }} className="row">
          <button className="btn go" disabled={busy}
            onClick={() => act(() => api.placeCall(c.session_id), 'Call placed.')}>
            {busy ? 'Dialling…' : c.status === 'scheduled' ? 'Place the call' : 'Retry call'}
          </button>
          <span className="muted small">
            Consent on record. {!phoneMode && '(Stub/Demo mode)'}
          </span>
        </div>
      )}

      {c.status === 'in_progress' && (
        <div style={{ marginTop: 12 }}>
          <div className="row" style={{ marginBottom: 10 }}>
            <button className="btn go" onClick={() => setWatching(!watching)}>
              {watching ? 'Stop watching' : 'Watch live'}
            </button>
            {!phoneMode && (
              <button
                className="btn sm"
                disabled={busy}
                onClick={() => {
                  const sampleTranscript =
                    'Interviewer: Walk me through your most relevant experience. ' +
                    'Candidate: I have spent five years building backend services in Python, ' +
                    'mostly with FastAPI and PostgreSQL. At my last company I owned the payments ' +
                    'service which handled about two hundred requests per second. I containerised ' +
                    'it with Docker and moved it onto managed infrastructure, which cut our ' +
                    'deployment time from an hour to under ten minutes. ' +
                    'Interviewer: Describe a difficult problem you solved. ' +
                    'Candidate: We had a slow query bringing down the reporting dashboard. ' +
                    'I profiled it, found a missing composite index, and restructured the query ' +
                    'to avoid a full table scan. Response time went from twelve seconds to under ' +
                    'four hundred milliseconds. ' +
                    'Interviewer: What is your notice period? ' +
                    'Candidate: I have a thirty day notice period and I am available to start ' +
                    'immediately after that.'
                  act(
                    () => api.submitTranscript(c.session_id, { transcript: sampleTranscript, duration_seconds: 360 }),
                    'Simulated call completed and evaluated. Report is ready for decision.'
                  )
                }}
              >
                Simulate Call Completion
              </button>
            )}
            <span className="muted small">Live transcript streams from candidate browser.</span>
          </div>
          {watching && <WatchLive sessionId={c.session_id} />}
          <p className="small muted" style={{ marginTop: 12 }}>
            Or paste a transcript to trigger evaluation manually.
          </p>
          <textarea className="field" rows={4} value={paste}
            onChange={(e) => setPaste(e.target.value)}
            placeholder="Paste the call transcript" />
          <div style={{ marginTop: 8 }}>
            <button className="btn" disabled={busy || paste.trim().length < 200}
              onClick={() => act(
                () => api.submitTranscript(c.session_id, { transcript: paste, duration_seconds: 360 }),
                'Transcript evaluated. The report is waiting on your decision.'
              )}>
              Evaluate transcript
            </button>
            {paste.trim().length > 0 && paste.trim().length < 200 && (
              <span className="muted small" style={{ marginLeft: 10 }}>
                Too short to evaluate fairly — needs at least 200 characters.
              </span>
            )}
          </div>
        </div>
      )}

      {c.report && (
        <div style={{ marginTop: 14, borderTop: '1px solid var(--line)', paddingTop: 12 }}>
          <div className="row">
            <span className="score" style={{ color: scoreColor(c.report.score) }}>
              {c.report.score}
            </span>
            <div className="stack">
              <span className="small">{c.report.suggested_next_step}</span>
              <span className="muted small">
                This is a recommendation. The decision is yours.
              </span>
            </div>
          </div>

          {c.report.human_decision === 'pending' ? (
            <div className="row" style={{ marginTop: 12 }}>
              <button className="btn go" disabled={busy}
                onClick={() => act(() => api.decide(c.report.id, { decision: 'advanced' }), 'Advanced.')}>
                Advance
              </button>
              <button className="btn" disabled={busy}
                onClick={() => act(() => api.decide(c.report.id, { decision: 'held' }), 'Put on hold.')}>
                Hold
              </button>
              <button className="btn stop" disabled={busy}
                onClick={() => act(() => api.decide(c.report.id, { decision: 'rejected' }), 'Rejected.')}>
                Reject
              </button>
            </div>
          ) : (
            <p className="small muted" style={{ marginBottom: 0 }}>
              You decided: <strong>{c.report.human_decision}</strong>
              {c.report.recommendation !== c.report.human_decision.replace('advanced', 'advance')
                .replace('rejected', 'reject').replace('held', 'hold')
                && ' — you overrode the AI recommendation.'}
            </p>
          )}
        </div>
      )}

      {c.transcript && (
        <div style={{ marginTop: 12 }}>
          <button className="btn sm" onClick={() => setShowTranscript(!showTranscript)}>
            {showTranscript ? 'Hide transcript' : 'Read transcript'}
          </button>
          {showTranscript && <div className="transcript">{c.transcript}</div>}
        </div>
      )}
    </div>
  )
}

function WatchLive({ sessionId }) {
  const [events, setEvents] = useState([])
  const [connected, setConnected] = useState(false)
  const [err, setErr] = useState('')
  const [notes, setNotes] = useState([])
  const [draft, setDraft] = useState('')
  const [savingNote, setSavingNote] = useState(false)
  const [callState, setCallState] = useState('idle') // idle | connecting | live
  const wsRef = useRef(null)
  const pcRef = useRef(null)
  const localStreamRef = useRef(null)
  const remoteAudioRef = useRef(null)
  const scroller = useRef(null)

  const sendWs = (obj) => {
    if (wsRef.current?.readyState === 1) {
      try { wsRef.current.send(JSON.stringify(obj)) } catch { /* ignore */ }
    }
  }

  useEffect(() => {
    // Prime the notes list from the DB so refreshes don't lose history.
    api.listNotes(sessionId).then(setNotes).catch(() => { /* ignore */ })
  }, [sessionId])

  useEffect(() => {
    const t = tokens.get()?.access_token
    if (!t) { setErr('Not signed in.'); return }
    const url = `${wsUrl(`/interviews/${sessionId}/watch`)}${wsUrl('/').includes('?') ? '&' : '?'}token=${encodeURIComponent(t)}`
    let ws
    try { ws = new WebSocket(url) } catch (e) { setErr(e.message); return }
    ws.onopen = () => { setConnected(true); wsRef.current = ws }
    ws.onclose = () => { setConnected(false); if (wsRef.current === ws) wsRef.current = null }
    ws.onerror = () => setErr('Live channel dropped. Refresh to reconnect.')
    ws.onmessage = async (m) => {
      let ev
      try { ev = JSON.parse(m.data) } catch { return }
      if (ev.type === 'note') {
        setNotes((prev) => {
          if (prev.some((n) => n.id === ev.note_id)) return prev
          return [
            ...prev,
            { id: ev.note_id, author_name: ev.author_name, body: ev.body, created_at: ev.at },
          ]
        })
        return
      }
      if (ev.type === 'rtc-answer') {
        const pc = pcRef.current
        if (!pc || !ev.sdp) return
        try { await pc.setRemoteDescription(new RTCSessionDescription(ev.sdp)) }
        catch (e) { setErr(`Answer failed: ${e.message}`) }
        return
      }
      if (ev.type === 'rtc-ice') {
        const pc = pcRef.current
        if (!pc || !ev.candidate) return
        try { await pc.addIceCandidate(new RTCIceCandidate(ev.candidate)) }
        catch { /* ignore late/dup ICE */ }
        return
      }
      setEvents((e) => [...e, ev])
    }
    return () => {
      try { ws.close() } catch { /* ignore */ }
      hangupBargeIn()
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionId])

  useEffect(() => {
    if (scroller.current) scroller.current.scrollTop = scroller.current.scrollHeight
  }, [events])

  const rows = events.reduce((acc, e) => {
    if (e.type === 'question') {
      acc.push({ q: e.question_text || `Question ${(e.question_index ?? 0) + 1}`, a: '', partial: '' })
    } else if (e.type === 'segment') {
      const last = acc[acc.length - 1]
      if (last && !last.a) { last.a = e.answer_text; last.partial = '' }
      else acc.push({ q: e.question_text, a: e.answer_text, partial: '' })
    } else if (e.type === 'partial' || e.type === 'final') {
      const last = acc[acc.length - 1]
      if (last) {
        if (e.type === 'partial') last.partial = e.text || ''
        else { last.a = ((last.a || '') + ' ' + (e.text || '')).trim(); last.partial = '' }
      }
    }
    return acc
  }, [])

  async function submitNote(e) {
    e?.preventDefault?.()
    const body = draft.trim()
    if (!body || savingNote) return
    setSavingNote(true)
    try {
      const saved = await api.addNote(sessionId, body)
      setNotes((prev) =>
        prev.some((n) => n.id === saved.id) ? prev : [...prev, saved]
      )
      setDraft('')
    } catch (ex) {
      setErr(ex.message)
    } finally {
      setSavingNote(false)
    }
  }

  async function startBargeIn() {
    if (callState !== 'idle') return
    setCallState('connecting'); setErr('')
    try {
      const pc = new RTCPeerConnection({
        iceServers: [{ urls: 'stun:stun.l.google.com:19302' }],
      })
      pcRef.current = pc
      pc.onicecandidate = (e) => {
        if (e.candidate) sendWs({ type: 'rtc-ice', candidate: e.candidate })
      }
      pc.ontrack = (e) => {
        if (remoteAudioRef.current) {
          remoteAudioRef.current.srcObject = e.streams[0]
          remoteAudioRef.current.play().catch(() => { /* autoplay */ })
        }
      }
      pc.onconnectionstatechange = () => {
        if (pc.connectionState === 'connected') setCallState('live')
        else if (['failed', 'closed', 'disconnected'].includes(pc.connectionState)) {
          hangupBargeIn()
        }
      }
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      localStreamRef.current = stream
      stream.getAudioTracks().forEach((t) => pc.addTrack(t, stream))
      const offer = await pc.createOffer()
      await pc.setLocalDescription(offer)
      sendWs({ type: 'rtc-offer', sdp: pc.localDescription })
    } catch (e) {
      setErr(`Couldn't start call: ${e.message}`)
      hangupBargeIn()
    }
  }

  function hangupBargeIn() {
    if (pcRef.current) sendWs({ type: 'hr-leave' })
    try { pcRef.current?.close() } catch { /* ignore */ }
    pcRef.current = null
    try { localStreamRef.current?.getTracks().forEach((t) => t.stop()) } catch { /* ignore */ }
    localStreamRef.current = null
    if (remoteAudioRef.current) remoteAudioRef.current.srcObject = null
    setCallState('idle')
  }

  return (
    <div className="watch-live-grid">
      <div className="watch-live" ref={scroller}>
        <div className="row" style={{ marginBottom: 8 }}>
          <span className={`pulse ${connected ? 'on' : ''}`} />
          <span className="small muted">
            {connected ? 'Live · streaming from candidate browser' : 'Connecting…'}
          </span>
        </div>
        {err && <div className="err">{err}</div>}
        {rows.length === 0 && <p className="muted small">Waiting for the candidate to start speaking…</p>}
        {rows.map((r, i) => (
          <div key={i} className="watch-row">
            <div><strong>Interviewer:</strong> {r.q}</div>
            <div>
              <strong>Candidate:</strong>{' '}
              {r.a || <em className="muted">…</em>}
              {r.partial && <em className="muted"> {r.partial}</em>}
            </div>
          </div>
        ))}
      </div>
      <div className="watch-notes">
        <div className="row" style={{ marginBottom: 8, flexWrap: 'wrap', gap: 8 }}>
          {callState === 'idle' && (
            <button className="btn go sm" onClick={startBargeIn}>
              Join call (talk to candidate)
            </button>
          )}
          {callState === 'connecting' && (
            <button className="btn sm" disabled>Connecting…</button>
          )}
          {callState === 'live' && (
            <>
              <span className="pulse on" />
              <span className="small">On the call with candidate</span>
              <button className="btn stop sm" onClick={hangupBargeIn}>Leave call</button>
            </>
          )}
        </div>
        <audio ref={remoteAudioRef} autoPlay playsInline />
        <div className="small" style={{ marginBottom: 6 }}>
          <strong>Your notes</strong>
          <span className="muted"> — shared with other recruiters watching this session</span>
        </div>
        <div className="notes-list">
          {notes.length === 0 && (
            <p className="muted small" style={{ margin: '4px 0' }}>
              No notes yet. Jot points as the interview runs — they're stamped and saved.
            </p>
          )}
          {notes.map((n) => (
            <div key={n.id} className="note-item">
              <div className="note-meta small muted">
                {n.author_name} · {new Date(n.created_at).toLocaleTimeString()}
              </div>
              <div className="note-body">{n.body}</div>
            </div>
          ))}
        </div>
        <form onSubmit={submitNote} style={{ marginTop: 8 }}>
          <textarea
            className="field"
            rows={2}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder="Add a note… (Enter to save, Shift+Enter for newline)"
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); submitNote() }
            }}
          />
          <div className="row" style={{ marginTop: 6 }}>
            <button className="btn sm" disabled={savingNote || !draft.trim()}>
              {savingNote ? 'Saving…' : 'Save note'}
            </button>
            <span className="muted small">Notes appear in the audit log too.</span>
          </div>
        </form>
      </div>
    </div>
  )
}

function ShareLink({ url, candidate, isLocalhost, onCopied }) {
  const [phone, setPhone] = useState('')
  const message = `Hi${candidate ? ' ' + candidate : ''}, we've set up a short AI screening for you. `
    + `Open this link in Chrome or Edge and click "I agree" to start: ${url}`

  // WhatsApp: strip non-digits, plus keep leading +. If empty phone, opens
  // WhatsApp with just the text (user picks the contact).
  const waPhone = phone.replace(/[^0-9]/g, '')
  const waUrl = waPhone
    ? `https://wa.me/${waPhone}?text=${encodeURIComponent(message)}`
    : `https://wa.me/?text=${encodeURIComponent(message)}`
  const smsUrl = `sms:${phone}?body=${encodeURIComponent(message)}`
  const emailUrl = `mailto:?subject=${encodeURIComponent('Your AI screening interview')}`
    + `&body=${encodeURIComponent(message)}`

  async function copy() {
    try { await navigator.clipboard.writeText(url); onCopied?.() }
    catch { /* browser blocked clipboard */ }
  }

  return (
    <div style={{ marginBottom: 12 }}>
      <p className="small" style={{ marginTop: 0 }}>
        <strong>Browser interview link</strong> — send this to the candidate. They open it in
        Chrome/Edge, agree, then speak with the AI. No phone provider needed.
      </p>
      <div className="row" style={{ flexWrap: 'wrap' }}>
        <input className="field" readOnly value={url}
          onFocus={(e) => e.target.select()} style={{ flex: '1 1 260px', minWidth: 220 }} />
        <button className="btn" onClick={copy}>Copy</button>
      </div>
      {isLocalhost && (
        <div className="err" style={{ borderLeftColor: 'var(--signal)', marginTop: 8 }}>
          <strong>This is a localhost link — the candidate can't open it.</strong>
          <div className="small muted">
            Start a tunnel (e.g. <code>lt --port 5173</code>), then set
            {' '}<code>PUBLIC_APP_URL</code> in backend/.env and restart the API.
          </div>
        </div>
      )}
      <div className="row" style={{ marginTop: 8, flexWrap: 'wrap' }}>
        <input className="field" value={phone} onChange={(e) => setPhone(e.target.value)}
          placeholder="Candidate phone (+91… — optional)"
          style={{ flex: '1 1 220px', minWidth: 180 }} />
        <a className="btn go" target="_blank" rel="noopener noreferrer" href={waUrl}>
          WhatsApp
        </a>
        <a className="btn" href={smsUrl}>SMS</a>
        <a className="btn" href={emailUrl}>Email</a>
      </div>
      <p className="small muted" style={{ marginTop: 6 }}>
        WhatsApp works even without a phone number (you pick the contact).
        Consent is recorded when the candidate clicks "I agree" on that page.
      </p>
    </div>
  )
}
