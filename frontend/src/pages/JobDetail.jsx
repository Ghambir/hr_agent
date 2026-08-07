import { useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'
import { api } from '../api/client'
import { Empty, ErrorNote, Loading, scoreColor } from '../components/ui'

export default function JobDetail() {
  const { id } = useParams()
  const [job, setJob] = useState(null)
  const [ranking, setRanking] = useState([])
  const [err, setErr] = useState('')
  const [adding, setAdding] = useState(false)
  const [f, setF] = useState({ name: '', resume_text: '' })
  const [busy, setBusy] = useState(false)

  async function load() {
    try {
      const [j, r] = await Promise.all([api.job(id), api.ranking(id)])
      setJob(j); setRanking(r)
    } catch (e) { setErr(e.message) }
  }
  useEffect(() => { load() }, [id])

  async function addCandidate(e) {
    e.preventDefault(); setBusy(true); setErr('')
    try {
      await api.addCandidate(id, f)
      setF({ name: '', resume_text: '' }); setAdding(false); load()
    } catch (e) { setErr(e.message) } finally { setBusy(false) }
  }

  if (!job) return <div className="body-pad">{err ? <ErrorNote message={err} /> : <Loading />}</div>

  return (
    <>
      <div className="head">
        <div className="spread">
          <div>
            <h1>{job.title}</h1>
            <p>{ranking.length} candidate{ranking.length === 1 ? '' : 's'} screened and ranked</p>
          </div>
          <button className="btn primary" onClick={() => setAdding(!adding)}>
            {adding ? 'Cancel' : 'Add a candidate'}
          </button>
        </div>
      </div>

      <div className="body-pad">
        <ErrorNote message={err} />

        {adding && (
          <div className="card">
            <form onSubmit={addCandidate}>
              <div className="form-row">
                <label htmlFor="n">Candidate name</label>
                <input id="n" className="field" value={f.name}
                  onChange={(e) => setF({ ...f, name: e.target.value })} required />
              </div>
              <div className="form-row">
                <label htmlFor="r">Resume text</label>
                <textarea id="r" className="field" rows={7} value={f.resume_text}
                  onChange={(e) => setF({ ...f, resume_text: e.target.value })}
                  placeholder="Paste the resume. The agent scores it against this role as soon as you save."
                  required />
              </div>
              <button className="btn go" disabled={busy}>
                {busy ? 'Screening' : 'Save and screen'}
              </button>
            </form>
          </div>
        )}

        {ranking.length === 0 && !adding && (
          <Empty title="No candidates yet">
            Add a candidate and the agent scores them against this role straight away.
          </Empty>
        )}

        {ranking.map((c, i) => (
          <CandidateCard key={c.candidate_id} c={c} rank={i + 1} onChange={load} />
        ))}
      </div>
    </>
  )
}

function CandidateCard({ c, rank, onChange }) {
  const [expanded, setExpanded] = useState(false)
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [phone, setPhone] = useState('')
  const [showPhone, setShowPhone] = useState(false)

  async function draft() {
    setBusy(true); setNote('')
    try {
      await api.createDraft(c.candidate_id)
      setNote('Draft written and added to your approvals. Nothing is sent until you approve it.')
    } catch (e) { setNote(e.message) } finally { setBusy(false) }
  }

  async function setupInterview() {
    setBusy(true); setNote('')
    try {
      const s = await api.createInterview(c.candidate_id, { phone_number: phone })
      setNote(
        `Interview prepared with ${s.questions.length} questions. It is held at ` +
        '"needs consent" — record their consent on the Calls page before dialling.'
      )
      setShowPhone(false); onChange()
    } catch (e) { setNote(e.message) } finally { setBusy(false) }
  }

  return (
    <div className="card">
      <div className="spread">
        <div className="row">
          <span className="id" style={{ minWidth: 22 }}>{String(rank).padStart(2, '0')}</span>
          <span className="score" style={{ color: scoreColor(c.score) }}>{c.score}</span>
          <div className="stack">
            <strong>{c.name || 'Unnamed'}</strong>
            <span className="muted small">{c.reasoning}</span>
          </div>
        </div>
        <button className="btn sm" onClick={() => setExpanded(!expanded)}>
          {expanded ? 'Close' : 'Actions'}
        </button>
      </div>

      {expanded && (
        <div style={{ marginTop: 14, borderTop: '1px solid var(--line)', paddingTop: 14 }}>
          {note && <div className="err" style={{ borderLeftColor: 'var(--beam)' }}>{note}</div>}

          {showPhone ? (
            <div>
              <div className="form-row">
                <label htmlFor={`p-${c.candidate_id}`}>Phone number</label>
                <input id={`p-${c.candidate_id}`} className="field" value={phone}
                  onChange={(e) => setPhone(e.target.value)} placeholder="+91…" />
              </div>
              <div className="row">
                <button className="btn go" onClick={setupInterview}
                  disabled={busy || phone.trim().length < 6}>
                  {busy ? 'Preparing' : 'Prepare interview'}
                </button>
                <button className="btn sm" onClick={() => setShowPhone(false)}>Cancel</button>
              </div>
            </div>
          ) : (
            <div className="row">
              <button className="btn" onClick={draft} disabled={busy}>Write outreach</button>
              <button className="btn" onClick={() => setShowPhone(true)} disabled={busy}>
                Set up AI phone screen
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
