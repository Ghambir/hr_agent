import { useEffect, useState } from 'react'
import { BrowserRouter, Link, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { api, onAuthLost, tokens } from './api/client'
import Login from './pages/Login'
import Jobs from './pages/Jobs'
import JobDetail from './pages/JobDetail'
import Approvals from './pages/Approvals'
import Calls from './pages/Calls'
import Review from './pages/Review'
import Console from './pages/Console'
import CandidateInterview from './pages/CandidateInterview'

export default function App() {
  const [user, setUser] = useState(undefined)

  const check = () => {
    if (!tokens.get()?.access_token) { setUser(null); return }
    api.me().then(setUser).catch(() => { tokens.clear(); setUser(null) })
  }
  useEffect(() => { check() }, [])
  useEffect(() => onAuthLost(() => setUser(null)), [])

  // Candidate URL /interview/:token is public — bypass the auth gate. Checked
  // ahead of the loading state so a not-yet-authenticated candidate lands
  // straight on the interview page.
  if (window.location.pathname.startsWith('/interview/')) {
    return (
      <BrowserRouter>
        <Routes>
          <Route path="/interview/:token" element={<CandidateInterview />} />
        </Routes>
      </BrowserRouter>
    )
  }

  if (user === undefined) return <div className="gate"><p className="muted">Loading…</p></div>
  if (!user) return <Login onIn={check} />

  return (
    <BrowserRouter>
      <Shell user={user} onOut={() => { tokens.clear(); setUser(null) }} />
    </BrowserRouter>
  )
}

function Shell({ user, onOut }) {
  const [counts, setCounts] = useState({ approvals: 0, decisions: 0 })
  const loc = useLocation()

  useEffect(() => {
    let alive = true
    const load = async () => {
      try {
        const [a, d] = await Promise.all([api.approvals(), api.pendingInterviews()])
        if (alive) setCounts({ approvals: a.length, decisions: d.length })
      } catch { /* counts are supplementary */ }
    }
    load()
    const id = setInterval(load, 8000)
    return () => { alive = false; clearInterval(id) }
  }, [loc.pathname])

  const link = (to, label, count) => (
    <Link to={to} className={loc.pathname === to || (to !== '/' && loc.pathname.startsWith(to)) ? 'on' : ''}>
      <span>{label}</span>
      {count > 0 && <span className="nav-count">{count}</span>}
    </Link>
  )

  return (
    <div className="shell">
      <nav className="rail">
        <div className="mark">Hire<span>Agent</span></div>
        <div className="mark-sub">Recruiting console</div>
        <div className="nav">
          {link('/console', 'Console')}
          {link('/jobs', 'Roles')}
          {link('/calls', 'Calls')}
          {link('/approvals', 'Approvals', counts.approvals)}
          {link('/decisions', 'Decisions', counts.decisions)}
        </div>
        <div className="rail-foot">
          <div className="small">{user.email}</div>
          <button onClick={onOut}>Sign out</button>
        </div>
      </nav>
      <main className="main">
        <Routes>
          <Route path="/" element={<Navigate to="/console" replace />} />
          <Route path="/console" element={<Console />} />
          <Route path="/jobs" element={<Jobs />} />
          <Route path="/jobs/:id" element={<JobDetail />} />
          <Route path="/calls" element={<Calls />} />
          <Route path="/approvals" element={<Approvals />} />
          <Route path="/decisions" element={<Review />} />
          <Route path="*" element={<Navigate to="/console" replace />} />
        </Routes>
      </main>
    </div>
  )
}
