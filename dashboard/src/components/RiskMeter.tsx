import { percent, score } from '../lib/format'
import { riskBand } from '../lib/queue'

/** Fraud probability as a bar from 0 to 100%, with a tick at the alert threshold. */
export function RiskMeter({ probability, threshold, size = 'small' }: { probability: number; threshold: number; size?: 'small' | 'large' }) {
  const band = riskBand(probability)
  return (
    <div className={`meter meter--${size} meter--${band}`}>
      <div className="meter__track" role="img"
        aria-label={`Fraud probability ${score(probability)}, alert threshold ${percent(threshold)}`}>
        <span className="meter__fill" style={{ width: `${probability * 100}%` }} />
        <span className="meter__threshold" style={{ left: `${threshold * 100}%` }} />
      </div>
      <span className="meter__value">{score(probability)}</span>
    </div>
  )
}
