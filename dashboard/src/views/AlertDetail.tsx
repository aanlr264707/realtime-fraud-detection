import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { ReasonBars } from '../components/ReasonBars'
import { ReviewPanel } from '../components/ReviewPanel'
import { RiskMeter } from '../components/RiskMeter'
import { Stamp } from '../components/Stamp'
import { CATEGORY_SHORT, dateTime, merchantCategory, money, percent } from '../lib/format'
import type { Alert } from '../types'

export function AlertDetail({ alert, analyst, onReviewed }: {
  alert: Alert
  analyst: string
  onReviewed: (alert: Alert) => void
}) {
  const [cardAlerts, setCardAlerts] = useState<Alert[] | null>(null)
  const sheet = useRef<HTMLElement>(null)

  // After a decision, bring the stamp into view.
  const reviewed = (updated: Alert) => {
    onReviewed(updated)
    const el = sheet.current
    if (!el) return
    const behavior = window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'
    if (el.scrollHeight > el.clientHeight) el.scrollTo({ top: 0, behavior })
    else el.scrollIntoView({ block: 'start', behavior })
  }

  // On narrow screens the case file sits under the queue: bring it into view when opened.
  useEffect(() => {
    if (window.matchMedia('(max-width: 1180px)').matches) sheet.current?.scrollIntoView({ block: 'start' })
  }, [])

  useEffect(() => {
    let current = true
    setCardAlerts(null)
    api.alerts({ cardId: alert.card_id, limit: 20 })
      .then((page) => current && setCardAlerts(page.items.filter((a) => a._id !== alert._id)))
      .catch(() => current && setCardAlerts([]))
    return () => { current = false }
  }, [alert._id, alert.card_id])

  return (
    <article className="case" aria-labelledby="case-title" ref={sheet}>
      <header className="case__head">
        <p className="case__eyebrow mono">{alert.transaction_id}</p>
        <h2 id="case-title" className="case__title">{money(alert.amount)} at {merchantCategory(alert.merchant_category).toLowerCase()}</h2>
        <p className="case__sub">
          Card <span className="mono">{alert.card_id}</span>, {alert.channel === 'online' ? 'online' : 'in store'},{' '}
          {dateTime(alert.transaction_time)}
        </p>
        <Stamp alert={alert} />
      </header>

      <section className="case__section">
        <h3>Model score</h3>
        <RiskMeter probability={alert.fraud_probability} threshold={alert.threshold} size="large" />
        <p className="muted small">Alert threshold {percent(alert.threshold)}. Model {alert.model_version}.</p>
      </section>

      <section className="case__section">
        <h3>Why it was flagged</h3>
        <ReasonBars reasons={alert.reasons} />
      </section>

      <section className="case__section">
        <h3>Transaction</h3>
        <dl className="facts">
          <div><dt>Merchant</dt><dd className="mono">{alert.merchant_id}</dd></div>
          <div><dt>Category</dt><dd>{merchantCategory(alert.merchant_category)}</dd></div>
          <div><dt>Location</dt><dd>{alert.latitude.toFixed(3)}, {alert.longitude.toFixed(3)}</dd></div>
          <div><dt>Alert raised</dt><dd>{dateTime(alert.created_at)}</dd></div>
        </dl>
      </section>

      <section className="case__section">
        <h3>Other alerts on this card</h3>
        {cardAlerts === null && <p className="muted small">Loading…</p>}
        {cardAlerts?.length === 0 && <p className="muted small">None. This is the card's only alert.</p>}
        {cardAlerts && cardAlerts.length > 0 && (
          <ul className="mini-list">
            {cardAlerts.map((a) => (
              <li key={a._id}>
                <span>{money(a.amount)}, {merchantCategory(a.merchant_category).toLowerCase()}</span>
                <span className="muted">{dateTime(a.transaction_time)}</span>
                <span className={`pill pill--${a.status}`}>{a.status === 'open' ? 'Open' : a.status === 'confirmed_fraud' ? 'Fraud' : 'Cleared'}</span>
              </li>
            ))}
          </ul>
        )}
      </section>

      {alert.history && alert.history.length > 0 && (
        <section className="case__section">
          <h3>Review history</h3>
          <ol className="history">
            {alert.history.map((h, i) => (
              <li key={i}>
                <strong>{h.status === 'confirmed_fraud' ? 'Confirmed fraud' : h.status === 'false_positive' ? 'Cleared' : 'Reopened'}</strong>
                {h.fraudCategory && <> ({CATEGORY_SHORT[h.fraudCategory].toLowerCase()})</>} by {h.analyst}, {dateTime(h.at)}
                {h.note && <p className="history__note">{h.note}</p>}
              </li>
            ))}
          </ol>
        </section>
      )}

      <footer className="case__decision">
        <ReviewPanel alert={alert} analyst={analyst} onReviewed={reviewed} />
      </footer>
    </article>
  )
}
