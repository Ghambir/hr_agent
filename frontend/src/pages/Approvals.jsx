import { useEffect, useState } from 'react'
import { api } from '../api/client'
import { Empty, ErrorNote, Loading } from '../components/ui'

export default function Approvals() {
  const [drafts, setDrafts] = useState(null)
  const [err, setErr] = useState('')

  const load = () => api.approvals().then(setDrafts).catch((e) => setErr(e.message))
  useEffect(() => { load() }, [])

  return (
    <>
      <div className="head">
        <h1>Approvals</h1>
        <p>Outreach the agent has written. Nothing sends until you approve it.</p>
      </div>
      <div className="body-pad">
        <ErrorNote message={err} />
        {drafts === null && <Loading what="Loading drafts" />}
        {drafts?.length === 0 && (
          <Empty title="Nothing waiting on you">
            Drafts appear here when the agent writes outreach for a candidate.
          </Empty>
        )}
        {drafts?.map((d) => <DraftCard key={d.id} d={d} onChange={load} />)}
      </div>
    </>
  )
}

function DraftCard({ d, onChange }) {
  const [subject, setSubject] = useState(d.subject)
  const [body, setBody] = useState(d.body)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  const edited = subject !== d.subject || body !== d.body

  async function act(fn) {
    setBusy(true); setErr('')
    try { await fn(); onChange() }
    catch (e) { setErr(e.message); setBusy(false) }
  }

  return (
    <div className="card waiting">
      <ErrorNote message={err} />
      <div className="form-row">
        <label>Subject</label>
        <input className="field" value={subject} onChange={(e) => setSubject(e.target.value)} />
      </div>
      <div className="form-row">
        <label>Message</label>
        <textarea className="field" rows={6} value={body} onChange={(e) => setBody(e.target.value)} />
      </div>
      <div className="row">
        <button className="btn go" disabled={busy}
          onClick={() => act(() => api.approve(d.id, { subject, body }))}>
          {edited ? 'Approve with my edits' : 'Approve'}
        </button>
        <button className="btn stop" disabled={busy} onClick={() => act(() => api.reject(d.id))}>
          Reject
        </button>
        {edited && <span className="muted small">Your edits will be saved with the approval.</span>}
      </div>
    </div>
  )
}
