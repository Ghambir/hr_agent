const BASE = import.meta.env.VITE_API_BASE || '/api'
const KEY = 'hireagent.tokens'

export const tokens = {
  get: () => { try { return JSON.parse(localStorage.getItem(KEY)) } catch { return null } },
  set: (t) => localStorage.setItem(KEY, JSON.stringify(t)),
  clear: () => localStorage.removeItem(KEY),
}

// Signals the app shell to bounce to /login when the refresh token is also
// dead. App.jsx subscribes.
const AUTH_LOST = 'hireagent:auth-lost'
export const onAuthLost = (fn) => {
  window.addEventListener(AUTH_LOST, fn)
  return () => window.removeEventListener(AUTH_LOST, fn)
}

let refreshInFlight = null

async function refreshAccessToken() {
  // Coalesce concurrent 401s onto one refresh call so we don't spam /auth/refresh.
  if (refreshInFlight) return refreshInFlight
  const stored = tokens.get()
  if (!stored?.refresh_token) return null
  refreshInFlight = (async () => {
    try {
      const res = await fetch(`${BASE}/auth/refresh`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ refresh_token: stored.refresh_token }),
      })
      if (!res.ok) return null
      const pair = await res.json()
      tokens.set(pair)
      return pair.access_token
    } catch {
      return null
    } finally {
      refreshInFlight = null
    }
  })()
  return refreshInFlight
}

async function doFetch(path, { method, headers, body }) {
  return fetch(`${BASE}${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  })
}

async function request(path, { method = 'GET', body, auth = true } = {}) {
  const buildHeaders = () => {
    const h = { 'Content-Type': 'application/json' }
    if (auth) {
      const t = tokens.get()
      if (t?.access_token) h.Authorization = `Bearer ${t.access_token}`
    }
    return h
  }

  let res = await doFetch(path, { method, headers: buildHeaders(), body })

  // Access token expired mid-session: try one silent refresh and replay.
  if (res.status === 401 && auth) {
    const fresh = await refreshAccessToken()
    if (fresh) {
      res = await doFetch(path, { method, headers: buildHeaders(), body })
    } else {
      tokens.clear()
      window.dispatchEvent(new CustomEvent(AUTH_LOST))
    }
  }

  if (res.status === 204) return null
  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    const detail = typeof data.detail === 'string'
      ? data.detail
      : Array.isArray(data.detail)
        ? data.detail.map((d) => d.msg).join(', ')
        : 'Something went wrong. Try again.'
    throw new Error(detail)
  }
  return data
}

export const api = {
  signup: (b) => request('/auth/signup', { method: 'POST', body: b, auth: false }),
  login: (b) => request('/auth/login', { method: 'POST', body: b, auth: false }),
  me: () => request('/auth/me'),

  jobs: () => request('/jobs'),
  createJob: (b) => request('/jobs', { method: 'POST', body: b }),
  job: (id) => request(`/jobs/${id}`),
  ranking: (id) => request(`/jobs/${id}/ranking`),
  candidates: (jobId) => request(`/jobs/${jobId}/candidates`),
  addCandidate: (jobId, b) => request(`/jobs/${jobId}/candidates`, { method: 'POST', body: b }),
  candidate: (id) => request(`/candidates/${id}`),
  createDraft: (id) => request(`/candidates/${id}/draft`, { method: 'POST' }),

  approvals: () => request('/approvals'),
  approve: (id, edits) => request(`/approvals/${id}/approve`, { method: 'POST', body: edits ?? {} }),
  reject: (id) => request(`/approvals/${id}/reject`, { method: 'POST' }),

  createInterview: (candidateId, b) =>
    request(`/candidates/${candidateId}/interview`, { method: 'POST', body: b }),
  consent: (sid, b) => request(`/interviews/${sid}/consent`, { method: 'POST', body: b }),
  placeCall: (sid) => request(`/interviews/${sid}/call`, { method: 'POST' }),
  submitTranscript: (sid, b) =>
    request(`/interviews/${sid}/transcript`, { method: 'POST', body: b }),
  pendingInterviews: () => request('/interviews/pending-review'),
  decide: (reportId, b) =>
    request(`/interviews/reports/${reportId}/decide`, { method: 'POST', body: b }),
  listNotes: (sid) => request(`/interviews/${sid}/notes`),
  addNote: (sid, body) =>
    request(`/interviews/${sid}/notes`, { method: 'POST', body: { body } }),

  command: (text) => request('/console/command', { method: 'POST', body: { text } }),
  activity: () => request('/console/activity'),
  telephony: () => request('/console/telephony'),

  // Public candidate-interview endpoints (no auth — token is the capability).
  publicSession: (t) => request(`/interview/${t}`, { auth: false }),
  publicConsent: (t, agree) =>
    request(`/interview/${t}/consent`, { method: 'POST', body: { agree }, auth: false }),
  publicSegment: (t, seg) =>
    request(`/interview/${t}/segment`, { method: 'POST', body: seg, auth: false }),
  publicComplete: (t, duration_seconds) =>
    request(`/interview/${t}/complete`, {
      method: 'POST', body: { duration_seconds }, auth: false,
    }),
}

// Where the API lives, exposed so pages can build absolute URLs (candidate
// share link) or WebSocket URLs (recruiter watch-live).
export const API_BASE = BASE
export function wsUrl(path) {
  // BASE might be relative ("/api"), absolute, or empty. Resolve against the
  // current origin, then swap http(s) → ws(s).
  const abs = new URL(BASE + path, window.location.origin)
  abs.protocol = abs.protocol === 'https:' ? 'wss:' : 'ws:'
  return abs.toString()
}
