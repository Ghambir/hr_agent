import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api/client'
import { Empty, ErrorNote, Loading } from '../components/ui'

export default function Jobs() {
  const [jobs, setJobs] = useState(null)
  const [err, setErr] = useState('')
  const [open, setOpen] = useState(false)
  const [f, setF] = useState({ title: '', description: '' })
  const [busy, setBusy] = useState(false)

  const load = () => api.jobs().then(setJobs).catch((e) => setErr(e.message))
  useEffect(() => { load() }, [])

  async function create(e) {
    e.preventDefault(); setBusy(true); setErr('')
    try {
      await api.createJob(f)
      setF({ title: '', description: '' }); setOpen(false); load()
    } catch (e) { setErr(e.message) } finally { setBusy(false) }
  }

  return (
    <>
      <div className="head">
        <div className="spread">
          <div>
            <h1>Roles</h1>
            <p>Each role holds its own candidates and their rankings.</p>
          </div>
          <button className="btn primary" onClick={() => setOpen(!open)}>
            {open ? 'Cancel' : 'Add a role'}
          </button>
        </div>
      </div>
      <div className="body-pad">
        <ErrorNote message={err} />
        {open && (
          <div className="card">
            <form onSubmit={create}>
              <div className="form-row">
                <label htmlFor="t">Job title</label>
                <input id="t" className="field" value={f.title}
                  onChange={(e) => setF({ ...f, title: e.target.value })} required />
              </div>
              <div className="form-row">
                <label htmlFor="d">Job description</label>
                <textarea id="d" className="field" rows={5} value={f.description}
                  onChange={(e) => setF({ ...f, description: e.target.value })}
                  placeholder="Skills, experience and responsibilities. The agent scores candidates against this." />
              </div>
              <button className="btn go" disabled={busy}>{busy ? 'Saving' : 'Save role'}</button>
            </form>
          </div>
        )}

        {jobs === null && <Loading what="Loading roles" />}
        {jobs?.length === 0 && (
          <Empty title="No roles yet">Add a role, then paste in resumes to start screening.</Empty>
        )}
        {jobs?.map((j) => (
          <Link key={j.id} to={`/jobs/${j.id}`} style={{ textDecoration: 'none', color: 'inherit' }}>
            <div className="card">
              <div className="spread">
                <div className="stack">
                  <strong style={{ fontFamily: 'var(--display)', fontSize: 15 }}>{j.title}</strong>
                  <span className="muted small">
                    {j.description ? j.description.slice(0, 96) : 'No description'}
                  </span>
                </div>
                <span className="id">{j.id.slice(0, 8)}</span>
              </div>
            </div>
          </Link>
        ))}
      </div>
    </>
  )
}
