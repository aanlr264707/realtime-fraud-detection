import { CATEGORY_SHORT } from '../lib/format'
import type { Alert } from '../types'

/** The review decision, stamped on the case file. */
export function Stamp({ alert }: { alert: Alert }) {
  if (alert.status === 'open') return null
  const fraud = alert.status === 'confirmed_fraud'
  return (
    <div className={fraud ? 'stamp stamp--fraud' : 'stamp stamp--cleared'} key={alert.updated_at}>
      <span className="stamp__word">{fraud ? 'Fraud' : 'Cleared'}</span>
      {fraud && alert.fraud_category && <span className="stamp__detail">{CATEGORY_SHORT[alert.fraud_category]}</span>}
    </div>
  )
}
