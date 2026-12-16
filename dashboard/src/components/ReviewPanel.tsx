import { useState, type FormEvent } from 'react'
import { api } from '../api'
import { CATEGORY_LABELS } from '../lib/format'
import type { Alert, AlertStatus, FraudCategory } from '../types'

const CATEGORIES = Object.keys(CATEGORY_LABELS) as FraudCategory[]

export function ReviewPanel({ alert, analyst, onReviewed }: {
  alert: Alert
  analyst: string
  onReviewed: (alert: Alert) => void
}) {
  const [category, setCategory] = useState<FraudCategory | ''>('')
  const [note, setNote] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<AlertStatus | null>(null)

  const submit = async (status: AlertStatus) => {
    if (!analyst.trim()) return setError('Enter your name under "Reviewing as" so the decision is attributed to you.')
    if (status === 'confirmed_fraud' && !category) return setError('Choose how the fraud happened before confirming.')
    setError(null)
    setBusy(status)
    try {
      const updated = await api.review(alert._id, {
        status, analyst: analyst.trim(), note: note.trim() || undefined,
        fraudCategory: status === 'confirmed_fraud' ? (category as FraudCategory) : undefined,
      })
      setNote('')
      onReviewed(updated)
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setBusy(null)
    }
  }

  const prevent = (event: FormEvent) => event.preventDefault()

  if (alert.status !== 'open') {
    return (
      <div className="review review--done">
        <button type="button" className="button button--quiet" disabled={busy !== null} onClick={() => submit('open')}>
          {busy === 'open' ? 'Reopening…' : 'Reopen case'}
        </button>
        {error && <p className="field-error" role="alert">{error}</p>}
      </div>
    )
  }

  return (
    <form className="review" onSubmit={prevent} aria-label="Decision">
      <div className="review__row">
        <label className="field">
          <span>If fraud, how did it happen?</span>
          <select value={category} onChange={(e) => setCategory(e.target.value as FraudCategory | '')}>
            <option value="">Choose a category</option>
            {CATEGORIES.map((c) => <option key={c} value={c}>{CATEGORY_LABELS[c]}</option>)}
          </select>
        </label>
        <label className="field">
          <span>Note (optional)</span>
          <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="What you checked" />
        </label>
      </div>
      {category === 'counterfeit' && (
        <p className="hint">Counterfeit confirmations feed the skimmer detector: it looks for the merchant victims have in common.</p>
      )}
      {error && <p className="field-error" role="alert">{error}</p>}
      <div className="review__actions">
        <button type="button" className="button button--fraud" disabled={busy !== null} onClick={() => submit('confirmed_fraud')}>
          {busy === 'confirmed_fraud' ? 'Confirming…' : 'Confirm fraud'}
        </button>
        <button type="button" className="button button--clear" disabled={busy !== null} onClick={() => submit('false_positive')}>
          {busy === 'false_positive' ? 'Clearing…' : 'Clear: not fraud'}
        </button>
      </div>
    </form>
  )
}
