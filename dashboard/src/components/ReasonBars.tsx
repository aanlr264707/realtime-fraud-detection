import type { Reason } from '../types'

/** Why the model raised the alert: each reason's share of the score, strongest first. */
export function ReasonBars({ reasons }: { reasons: Reason[] }) {
  if (!reasons.length) return <p className="muted">No reason codes recorded.</p>
  const max = Math.max(...reasons.map((r) => r.contribution))
  return (
    <ol className="reasons">
      {reasons.map((reason) => (
        <li key={reason.feature}>
          <span className="reasons__text">{reason.description}</span>
          <span className="reasons__bar" aria-hidden="true"><span style={{ width: `${(reason.contribution / max) * 100}%` }} /></span>
        </li>
      ))}
    </ol>
  )
}
