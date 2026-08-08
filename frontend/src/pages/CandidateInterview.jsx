import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useParams } from 'react-router-dom'
import { api, wsUrl } from '../api/client'

// Web Speech API vendor prefix. Chrome/Edge only.
const SR = window.SpeechRecognition || window.webkitSpeechRecognition
const TTS = typeof window !== 'undefined' && 'speechSynthesis' in window

// Length of continuous silence after speech before we consider the answer done
// and move on. 2.5s roughly matches how a human interviewer decides "yeah,
// they're done." Shorter feels rushed; longer feels awkward.
const SILENCE_TIMEOUT_MS = 2500
// Grace time after AI stops speaking before mic starts. Just enough to avoid
// picking up the tail end of the TTS voice as candidate speech.
const AI_TO_MIC_GAP_MS = 400

export default function CandidateInterview() {
  const { token } = useParams()
  const [session, setSession] = useState(null)
  const [err, setErr] = useState('')
  const [stage, setStage] = useState('loading')
  const [qIndex, setQIndex] = useState(0)
  const [partial, setPartial] = useState('')
  const [answer, setAnswer] = useState('')
  const [phase, setPhase] = useState('idle') // idle | speaking | listening | thinking | recruiter
  const [busy, setBusy] = useState(false)
  const [ttsWarning, setTtsWarning] = useState(false)
  const [elapsed, setElapsed] = useState(0)
  const [recruiterLive, setRecruiterLive] = useState(false)

  const startedAt = useRef(null)
  const wsRef = useRef(null)
  const recogRef = useRef(null)
  const silenceTimerRef = useRef(null)
  const answerRef = useRef('')      // mirrors `answer` for use inside timers
  const advancingRef = useRef(false) // guard against double-advance
  const pcRef = useRef(null)        // RTCPeerConnection for recruiter barge-in
  const localStreamRef = useRef(null)
  const remoteAudioRef = useRef(null)
  const recruiterLiveRef = useRef(false)

  const load = useCallback(async () => {
    try {
      const s = await api.publicSession(token)
      setSession(s)
      if (s.already_completed) setStage('already')
      else if (s.consent_given) setStage('interview')
      else setStage('consent')
    } catch (e) { setErr(e.message) }
  }, [token])

  useEffect(() => { load() }, [load])

  // Elapsed-call timer.
  useEffect(() => {
    if (stage !== 'interview') return
    if (!startedAt.current) startedAt.current = Date.now()
    const id = setInterval(() => {
      setElapsed(Math.floor((Date.now() - startedAt.current) / 1000))
    }, 1000)
    return () => clearInterval(id)
  }, [stage])

  // Live WebSocket for the recruiter's Watch-Live panel — also carries the
  // WebRTC signalling channel used when the recruiter barges into the call.
  useEffect(() => {
    if (stage !== 'interview' || wsRef.current) return
    try {
      const ws = new WebSocket(wsUrl(`/interview/${token}/live`))
      ws.onopen = () => { wsRef.current = ws }
      ws.onclose = () => { if (wsRef.current === ws) wsRef.current = null }
      ws.onmessage = (m) => {
        let ev
        try { ev = JSON.parse(m.data) } catch { return }
        // Only handle recruiter-originated events; the backend already
        // filters our own echoes but be defensive.
        if (ev.from === 'candidate') return
        if (ev.type === 'rtc-offer') handleRecruiterOffer(ev)
        else if (ev.type === 'rtc-ice') handleRecruiterIce(ev)
        else if (ev.type === 'hr-leave') endRecruiterCall()
      }
      return () => { try { ws.close() } catch { /* ignore */ } }
    } catch { /* best-effort */ }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stage, token])

  const sendWs = (obj) => {
    if (wsRef.current?.readyState === 1) {
      try { wsRef.current.send(JSON.stringify(obj)) } catch { /* ignore */ }
    }
  }

  // --- Recruiter barge-in (WebRTC) ---

  const pauseAiVoiceLoop = useCallback(() => {
    // Silence the AI's TTS and stop the STT so the recruiter's voice isn't
    // treated as a candidate answer, and their words aren't drowned out.
    try { window.speechSynthesis?.cancel() } catch { /* ignore */ }
    stopMic()
    if (silenceTimerRef.current) { clearTimeout(silenceTimerRef.current); silenceTimerRef.current = null }
    setPhase('recruiter')
  }, [stopMic])

  const resumeAiVoiceLoop = useCallback(async () => {
    // Re-play the current question and hand the mic back to the AI loop, so
    // the candidate can pick up where they left off.
    if (stage !== 'interview') return
    const q = session?.questions?.[qIndex]
    if (q) {
      await speak(q.text)
      await new Promise((r) => setTimeout(r, AI_TO_MIC_GAP_MS))
    }
    startMic()
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stage, qIndex, session])

  async function handleRecruiterOffer(ev) {
    if (recruiterLiveRef.current) return  // ignore duplicates
    recruiterLiveRef.current = true
    setRecruiterLive(true)
    pauseAiVoiceLoop()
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
          remoteAudioRef.current.play().catch(() => { /* autoplay may need user gesture */ })
        }
      }
      pc.onconnectionstatechange = () => {
        if (['failed', 'closed', 'disconnected'].includes(pc.connectionState)) {
          endRecruiterCall()
        }
      }
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      localStreamRef.current = stream
      stream.getAudioTracks().forEach((t) => pc.addTrack(t, stream))
      await pc.setRemoteDescription(new RTCSessionDescription(ev.sdp))
      const answer = await pc.createAnswer()
      await pc.setLocalDescription(answer)
      sendWs({ type: 'rtc-answer', sdp: pc.localDescription })
    } catch (e) {
      setErr(`Recruiter join failed: ${e.message}`)
      endRecruiterCall()
    }
  }

  async function handleRecruiterIce(ev) {
    const pc = pcRef.current
    if (!pc || !ev.candidate) return
    try { await pc.addIceCandidate(new RTCIceCandidate(ev.candidate)) }
    catch { /* ignore late/dup ICE */ }
  }

  function endRecruiterCall() {
    if (!recruiterLiveRef.current && !pcRef.current) return
    recruiterLiveRef.current = false
    setRecruiterLive(false)
    try { pcRef.current?.close() } catch { /* ignore */ }
    pcRef.current = null
    try { localStreamRef.current?.getTracks().forEach((t) => t.stop()) } catch { /* ignore */ }
    localStreamRef.current = null
    if (remoteAudioRef.current) remoteAudioRef.current.srcObject = null
    resumeAiVoiceLoop()
  }

  // TTS with autoplay-recovery. Chrome will silently mute the first speak()
  // call after a user gesture unless we prime speechSynthesis.
  const speak = useCallback((text) => new Promise((resolve) => {
    if (!TTS) { setTtsWarning(true); resolve(); return }
    try {
      const u = new SpeechSynthesisUtterance(text)
      u.rate = 0.98
      const voices = window.speechSynthesis.getVoices()
      const preferred = voices.find((v) => /en[-_]?IN/i.test(v.lang))
        || voices.find((v) => /en/i.test(v.lang))
      if (preferred) u.voice = preferred
      u.onstart = () => setPhase('speaking')
      u.onend = () => resolve()
      u.onerror = () => { setTtsWarning(true); resolve() }
      window.speechSynthesis.cancel()
      window.speechSynthesis.speak(u)
      setTimeout(() => {
        if (!window.speechSynthesis.speaking && !window.speechSynthesis.pending) {
          setTtsWarning(true); resolve()
        }
      }, 1500)
    } catch { setTtsWarning(true); resolve() }
  }), [])

  const stopMic = useCallback(() => {
    try { recogRef.current?.stop() } catch { /* ignore */ }
    recogRef.current = null
    if (silenceTimerRef.current) {
      clearTimeout(silenceTimerRef.current)
      silenceTimerRef.current = null
    }
  }, [])

  const advance = useCallback(async () => {
    if (advancingRef.current) return
    advancingRef.current = true
    stopMic()
    setPhase('thinking')
    const q = session.questions[qIndex]
    try {
      await api.publicSegment(token, {
        question_index: qIndex,
        question_text: q.text,
        answer_text: answerRef.current,
      })
      if (qIndex + 1 < session.questions.length) {
        setQIndex((n) => n + 1)
      } else {
        const dur = startedAt.current
          ? Math.round((Date.now() - startedAt.current) / 1000) : 0
        await api.publicComplete(token, dur)
        sendWs({ type: 'complete' })
        setStage('done')
      }
    } catch (e) {
      setErr(e.message)
    } finally {
      advancingRef.current = false
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [qIndex, session, token, stopMic])

  const armSilenceTimer = useCallback(() => {
    if (silenceTimerRef.current) clearTimeout(silenceTimerRef.current)
    silenceTimerRef.current = setTimeout(() => {
      // Only auto-advance if we actually got some speech; otherwise stay put.
      if (answerRef.current.trim().length > 0) advance()
    }, SILENCE_TIMEOUT_MS)
  }, [advance])

  const startMic = useCallback(() => {
    if (!SR) {
      setErr('This browser does not support live speech recognition. Please open the link in Chrome or Edge.')
      return
    }
    try {
      const recog = new SR()
      recog.continuous = true
      recog.interimResults = true
      recog.lang = 'en-IN'
      recog.onstart = () => setPhase('listening')
      recog.onresult = (e) => {
        let interim = ''
        let finalText = ''
        for (let i = e.resultIndex; i < e.results.length; i++) {
          const chunk = e.results[i][0].transcript
          if (e.results[i].isFinal) finalText += chunk + ' '
          else interim += chunk
        }
        setPartial(interim)
        if (finalText) {
          setAnswer((a) => {
            const next = (a + ' ' + finalText).trim()
            answerRef.current = next
            return next
          })
        }
        sendWs({
          type: interim ? 'partial' : 'final',
          question_index: qIndex,
          text: interim || finalText,
        })
        // Reset silence timer on every result event (interim or final).
        armSilenceTimer()
      }
      recog.onerror = (e) => {
        // 'no-speech' is expected when the candidate says nothing for a while;
        // don't treat it as a hard error. Anything else, tell them.
        if (e.error && e.error !== 'no-speech') {
          setErr(`Mic error: ${e.error}`)
        }
      }
      recog.onend = () => {
        // Recognition sometimes ends on its own (browser timeout). If we're
        // still in listening phase and haven't advanced, restart it.
        if (phase === 'listening' && !advancingRef.current) {
          try { recog.start() } catch { /* ignore */ }
        }
      }
      recog.start()
      recogRef.current = recog
      armSilenceTimer()
    } catch (e) { setErr(e.message) }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [qIndex, armSilenceTimer])

  // The whole conversation loop: on each new question, speak it, then auto-listen.
  useEffect(() => {
    if (stage !== 'interview' || !session?.questions?.length) return
    const q = session.questions[qIndex]
    if (!q) return
    let cancelled = false
    setPartial(''); setAnswer(''); answerRef.current = ''; setTtsWarning(false)
    sendWs({ type: 'question', question_index: qIndex, question_text: q.text })
    ;(async () => {
      await speak(q.text)
      if (cancelled) return
      // Small gap so we don't catch the tail of the AI voice as speech.
      await new Promise((r) => setTimeout(r, AI_TO_MIC_GAP_MS))
      if (cancelled) return
      startMic()
    })()
    return () => {
      cancelled = true
      try { window.speechSynthesis?.cancel() } catch { /* ignore */ }
      stopMic()
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [qIndex, stage])

  async function agree() {
    setBusy(true); setErr('')
    // Prime the TTS engine while we still have the user-gesture context, or
    // Chrome will silently mute the first speak() after this async flow.
    if (TTS) {
      try {
        const primer = new SpeechSynthesisUtterance(' ')
        primer.volume = 0
        window.speechSynthesis.speak(primer)
      } catch { /* ignore */ }
    }
    try {
      await api.publicConsent(token, true)
      await load()
    } catch (e) { setErr(e.message) } finally { setBusy(false) }
  }

  async function decline() {
    setBusy(true); setErr('')
    try { await api.publicConsent(token, false); await load() }
    catch (e) { setErr(e.message) } finally { setBusy(false) }
  }

  async function hangup() {
    try { window.speechSynthesis?.cancel() } catch { /* ignore */ }
    stopMic()
    setBusy(true)
    try {
      // Persist whatever we have for the current question, then complete.
      const q = session?.questions?.[qIndex]
      if (q && answerRef.current.trim()) {
        await api.publicSegment(token, {
          question_index: qIndex, question_text: q.text, answer_text: answerRef.current,
        })
      }
      await api.publicComplete(token, elapsed)
      sendWs({ type: 'complete' })
      setStage('done')
    } catch (e) { setErr(e.message) } finally { setBusy(false) }
  }

  const total = session?.questions?.length || 0
  const currentQ = useMemo(
    () => session?.questions?.[qIndex]?.text || '',
    [session, qIndex]
  )

  const mmss = (s) => `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`

  return (
    <div className="candidate">
      <div className="candidate-card call-card">
        <div className="candidate-brand">
          {session ? <span>{session.company} · {session.role}</span> : 'Interview'}
        </div>
        {err && <div className="err">{err}</div>}

        {stage === 'loading' && <p className="muted">Loading your interview…</p>}

        {stage === 'already' && (
          <>
            <h1>You've already completed this interview.</h1>
            <p className="muted">Thanks for your time. A recruiter will be in touch.</p>
          </>
        )}

        {stage === 'consent' && session && (
          <>
            <h1>Before we begin</h1>
            <p style={{ whiteSpace: 'pre-line' }}>{session.disclosure}</p>
            <p className="muted small">
              This runs entirely in your browser. The AI asks each question aloud, then listens
              for your answer — like a normal phone interview. You can end the call at any time.
            </p>
            <div className="row" style={{ marginTop: 16 }}>
              <button className="btn go big" disabled={busy} onClick={agree}>
                {busy ? 'Starting…' : 'I agree — start the call'}
              </button>
              <button className="btn stop" disabled={busy} onClick={decline}>No thanks</button>
            </div>
            {!SR && (
              <p className="err" style={{ marginTop: 12 }}>
                Your browser does not support live speech recognition. Please open this link in Chrome or Edge.
              </p>
            )}
          </>
        )}

        {stage === 'interview' && session && (
          <>
            <div className="call-header">
              <div className={`call-orb phase-${phase}`}>
                <span className="call-orb-inner" />
              </div>
              <div className="call-header-meta">
                <div className="call-phase-label">
                  {phase === 'speaking' && 'AI is speaking…'}
                  {phase === 'listening' && 'Listening — speak your answer'}
                  {phase === 'thinking' && 'Got it, next question coming…'}
                  {phase === 'recruiter' && 'Recruiter is on the line — speak with them'}
                  {phase === 'idle' && 'Connecting…'}
                </div>
                <div className="call-timer">{mmss(elapsed)} · Q{qIndex + 1}/{total}</div>
              </div>
              <button className="btn stop" disabled={busy} onClick={hangup}>
                End call
              </button>
            </div>
            <audio ref={remoteAudioRef} autoPlay playsInline />
            {recruiterLive && (
              <div className="err" style={{ borderLeftColor: 'var(--go)' }}>
                <strong>A recruiter has joined the call.</strong>
                <div className="small muted">The AI is paused. You're now speaking with a person.</div>
              </div>
            )}

            <h1 className="candidate-question">{currentQ || 'Loading question…'}</h1>

            {ttsWarning && (
              <div className="err" style={{ borderLeftColor: 'var(--signal)' }}>
                <strong>Your browser blocked auto-play.</strong>
                <div className="small">Read the question above — or click Replay to hear it.</div>
              </div>
            )}

            <div className="candidate-transcript">
              <strong>You said:</strong>
              <div>{answer || <em className="muted">Waiting for you to speak…</em>}</div>
              {partial && <div className="muted small"><em>{partial}</em></div>}
            </div>

            <div className="row" style={{ marginTop: 12 }}>
              <button className="btn sm" disabled={busy} onClick={() => speak(currentQ)}>
                Replay question
              </button>
              <button className="btn sm" disabled={busy || phase !== 'listening'}
                onClick={advance}>
                Skip to next
              </button>
            </div>
            <p className="small muted" style={{ marginTop: 6 }}>
              The call auto-advances a couple of seconds after you stop speaking.
              If your mic isn't picking you up, just type your answer above and click "Skip to next".
            </p>
          </>
        )}

        {stage === 'done' && (
          <>
            <h1>Call ended. Thank you!</h1>
            <p className="muted">A recruiter will review the conversation and be in touch.</p>
          </>
        )}
      </div>
    </div>
  )
}
