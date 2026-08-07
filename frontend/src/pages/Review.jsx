import { useEffect, useState } from 'react'
import { api } from '../api/client'
import { Empty, ErrorNote, Loading, RecommendationStamp, scoreColor } from '../components/ui'

export default function Review() {
  const [reports, setReports] = useState(null)
  const [err, setErr] = useState('')

  const load = () => api.pendingInterviews().then(setReports).catch((e) => setErr(e.message))
  useEffect(() => { load() }, [])

  return (
    <>
      <div className="head">
        <h1>Decisions</h1>
        <p>Interview reports from the agent. You decide who moves forward.</p>
      </div>
      <div className="body-pad">
        <ErrorNote message={err} />
        {reports === null && <Loading what="Loading reports" />}
        {reports?.length === 0 && (
          <Empty title="Nothing waiting on you">
            Completed phone screens appear here for your decision.
          </Empty>
        )}
        {reports?.map((r) => <ReportCard key={r.id} r={r} onChange={load} />)}
      </div>
    </>
  )
}

function ReportCard({ r, onChange }) {
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState('')
  const [err, setErr] = useState('')

  async function decide(decision) {
    setBusy(true); setErr('')
    try { await api.decide(r.id, { decision, note }); onChange() }
    catch (e) { setErr(e.message); setBusy(false) }
  }

  return (
    <div className="card waiting">
      <ErrorNote message={err} />
      <div className="spread">
        <div className="row">
          <span className="score" style={{ color: scoreColor(r.overall_score) }}>
            {r.overall_score}
          </span>
          <div className="stack">
            <RecommendationStamp value={r.recommendation} />
            <span className="muted small">{r.reasoning}</span>
          </div>
        </div>
      </div>

      {r.competencies?.length > 0 && (
        <div className="bars">
          {r.competencies.map((c) => (
            <div className="bar-row" key={c.name}>
              <span className="muted">{c.name}</span>
              <span className="bar"><i style={{ width: `${c.score}%` }} /></span>
              <span className="id">{c.score}</span>
            </div>
          ))}
        </div>
      )}

      {r.strengths?.length > 0 && (
        <div style={{ marginTop: 12 }}>
          <label>Strengths</label>
          <div className="chips">{r.strengths.map((s) => <span className="chip" key={s}>{s}</span>)}</div>
        </div>
      )}
      {r.concerns?.length > 0 && (
        <div style={{ marginTop: 10 }}>
          <label>Concerns</label>
          <div className="chips">{r.concerns.map((s) => <span className="chip" key={s}>{s}</span>)}</div>
        </div>
      )}

      <div style={{ marginTop: 14 }}>
        <label htmlFor={`n-${r.id}`}>Your note (optional)</label>
        <input id={`n-${r.id}`} className="field" value={note}
          onChange={(e) => setNote(e.target.value)}
          placeholder="Why you decided this way" />
      </div>

      <div className="row" style={{ marginTop: 12 }}>
        <button className="btn go" disabled={busy} onClick={() => decide('advanced')}>Advance</button>
        <button className="btn" disabled={busy} onClick={() => decide('held')}>Hold</button>
        <button className="btn stop" disabled={busy} onClick={() => decide('rejected')}>Reject</button>
        <span className="muted small">You can disagree with the agent.</span>
      </div>
    </div>
  )
}
