import { useState } from 'react'
import { api, tokens } from '../api/client'
import { ErrorNote } from '../components/ui'

export default function Login({ onIn }) {
  const [mode, setMode] = useState('login')
  const [f, setF] = useState({ company_name: '', email: '', password: '' })
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)

  const set = (k) => (e) => setF({ ...f, [k]: e.target.value })

  async function submit(e) {
    e.preventDefault()
    setBusy(true); setErr('')
    try {
      const t = mode === 'login'
        ? await api.login({ email: f.email, password: f.password })
        : await api.signup(f)
      tokens.set(t)
      onIn()
    } catch (e) { setErr(e.message) } finally { setBusy(false) }
  }

  return (
    <div className="gate">
      <div className="gate-box">
        <h1>Hire<span>Agent</span></h1>
        <p className="tag">
          The agent reads every resume and drafts every call. You decide who moves forward.
        </p>
        <ErrorNote message={err} />
        <form onSubmit={submit}>
          {mode === 'signup' && (
            <div className="form-row">
              <label htmlFor="co">Company name</label>
              <input id="co" className="field" value={f.company_name}
                onChange={set('company_name')} required />
            </div>
          )}
          <div className="form-row">
            <label htmlFor="em">Work email</label>
            <input id="em" className="field" type="email" value={f.email}
              onChange={set('email')} required autoComplete="email" />
          </div>
          <div className="form-row">
            <label htmlFor="pw">Password</label>
            <input id="pw" className="field" type="password" value={f.password}
              onChange={set('password')} required minLength={8}
              autoComplete={mode === 'login' ? 'current-password' : 'new-password'} />
          </div>
          <button className="btn primary" style={{ width: '100%', padding: 10 }}
            disabled={busy}>
            {busy ? 'Working' : mode === 'login' ? 'Sign in' : 'Create workspace'}
          </button>
        </form>
        <p className="small muted" style={{ marginTop: 16 }}>
          {mode === 'login' ? 'No workspace yet? ' : 'Already set up? '}
          <button className="switch" onClick={() => { setMode(mode === 'login' ? 'signup' : 'login'); setErr('') }}>
            {mode === 'login' ? 'Create one' : 'Sign in'}
          </button>
        </p>
      </div>
    </div>
  )
}
