import type React from 'react'
import { merchantCategory, percent, score } from '../lib/format'
import type { AlertStats } from '../types'

function Bars({ rows, unit, valueWidth = '5.5rem' }: { rows: { label: string; value: number; note?: string }[]; unit: string; valueWidth?: string }) {
  const max = Math.max(1, ...rows.map((r) => r.value))
  return (
    <ul className="bars" style={{ '--value-w': valueWidth } as React.CSSProperties}>
      {rows.map((row) => (
        <li key={row.label}>
          <span className="bars__label">{row.label}</span>
          <span className="bars__track" aria-hidden="true"><span style={{ width: `${(row.value / max) * 100}%` }} /></span>
          <span className="bars__value">{row.value} {unit}{row.note && <span className="muted"> {row.note}</span>}</span>
        </li>
      ))}
    </ul>
  )
}

export function InsightsView({ stats }: { stats: AlertStats | null }) {
  if (!stats) return <p className="empty">Loading…</p>
  const reviewed = stats.byStatus.confirmed_fraud + stats.byStatus.false_positive
  return (
    <section className="insights" aria-labelledby="insights-title">
      <header className="view-head">
        <h2 id="insights-title">How the model is doing</h2>
        <p className="muted">From analyst decisions on {reviewed} reviewed alerts.</p>
      </header>
      <dl className="tiles">
        <div className="tile tile--hero">
          <dt>Precision measured by analysts</dt>
          <dd>{stats.reviewedPrecision === null ? '–' : percent(stats.reviewedPrecision)}</dd>
          <p className="small muted">Share of reviewed alerts confirmed as fraud</p>
        </div>
        <div className="tile"><dt>Open</dt><dd>{stats.byStatus.open}</dd></div>
        <div className="tile"><dt>Confirmed fraud</dt><dd>{stats.byStatus.confirmed_fraud}</dd></div>
        <div className="tile"><dt>Cleared</dt><dd>{stats.byStatus.false_positive}</dd></div>
      </dl>
      <div className="insights__grid">
        <figure className="panel">
          <figcaption><h3>Most common reasons</h3></figcaption>
          <Bars unit="alerts" rows={stats.topReasons.map((r) => ({ label: r.description, value: r.count }))} />
        </figure>
        <figure className="panel">
          <figcaption><h3>Alerts by merchant category</h3></figcaption>
          <Bars unit="alerts" valueWidth="10rem" rows={stats.byCategory.map((c) => ({
            label: merchantCategory(c.category), value: c.count, note: `avg ${score(c.avgProbability)}`,
          }))} />
        </figure>
      </div>
    </section>
  )
}
