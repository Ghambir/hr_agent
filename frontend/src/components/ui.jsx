export function Stamp({ kind, children }) {
  return <span className={`stamp ${kind}`}>{children}</span>
}

/* Decision state is the core vocabulary of this product, so it gets one
   consistent visual treatment everywhere it appears. */
export function DecisionStamp({ decision }) {
  if (decision === 'pending') return <Stamp kind="await">Waiting on you</Stamp>
  if (decision === 'advanced' || decision === 'approved') return <Stamp kind="ok">Advanced</Stamp>
  if (decision === 'rejected') return <Stamp kind="no">Rejected</Stamp>
  if (decision === 'held') return <Stamp kind="idle">On hold</Stamp>
  return <Stamp kind="idle">{decision}</Stamp>
}

export function RecommendationStamp({ value }) {
  const map = { advance: 'ok', reject: 'no', hold: 'idle' }
  return <Stamp kind={map[value] || 'idle'}>AI suggests: {value}</Stamp>
}

export function CallStatus({ status }) {
  if (status === 'in_progress') {
    return <span className="row" style={{ gap: 6 }}><i className="live-dot" /> <span className="small">On call now</span></span>
  }
  const labels = {
    awaiting_consent: ['await', 'Needs consent'],
    scheduled: ['idle', 'Ready to dial'],
    completed: ['ok', 'Call finished'],
    declined: ['no', 'Consent declined'],
    no_answer: ['idle', 'No answer'],
    failed: ['no', 'Call failed'],
  }
  const [kind, label] = labels[status] || ['idle', status]
  return <Stamp kind={kind}>{label}</Stamp>
}

export function Empty({ title, children }) {
  return (
    <div className="empty">
      <strong>{title}</strong>
      {children}
    </div>
  )
}

export function ErrorNote({ message }) {
  if (!message) return null
  return <div className="err">{message}</div>
}

export function Loading({ what = 'Loading' }) {
  return <p className="muted small">{what}…</p>
}

export function scoreColor(score) {
  if (score >= 65) return 'var(--settled)'
  if (score >= 35) return 'var(--signal)'
  return 'var(--halt)'
}
