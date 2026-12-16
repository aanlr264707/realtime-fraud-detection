import { useState } from 'react'
import { reissueCsv } from '../lib/csv'
import { pValue, shortDate } from '../lib/format'
import type { Compromise } from '../types'

function download(compromise: Compromise) {
  const blob = new Blob([reissueCsv(compromise)], { type: 'text/csv' })
  const url = URL.createObjectURL(blob)
  const link = Object.assign(document.createElement('a'), { href: url, download: `reissue-${compromise.merchant_id}.csv` })
  link.click()
  URL.revokeObjectURL(url)
}

export function SkimmersView({ compromises, fresh }: { compromises: Compromise[]; fresh: Set<string> }) {
  const [open, setOpen] = useState<string | null>(compromises[0]?.merchant_id ?? null)
  return (
    <section className="skimmers" aria-labelledby="skimmers-title">
      <header className="view-head">
        <h2 id="skimmers-title">Suspected skimmers</h2>
        <p className="muted">
          Merchants where confirmed counterfeit victims shopped in the same week far more often than the merchant's
          normal traffic explains. Reissuing the exposed cards stops the copies before they are spent.
        </p>
      </header>
      {compromises.length === 0 && <p className="empty">No compromised merchants detected yet.</p>}
      <ol className="skimmer-list">
        {compromises.map((c) => {
          const expanded = open === c.merchant_id
          const victims = new Set(c.victims)
          return (
            <li key={c.merchant_id} className={fresh.has(c.merchant_id) ? 'skimmer is-fresh' : 'skimmer'}>
              <button type="button" className="skimmer__head" aria-expanded={expanded} onClick={() => setOpen(expanded ? null : c.merchant_id)}>
                <span className="skimmer__merchant mono">{c.merchant_id}</span>
                <span className="skimmer__fact"><strong>{c.victims.length}</strong> victims</span>
                <span className="skimmer__fact"><strong>{c.exposed_count}</strong> cards to reissue</span>
                <span className="skimmer__fact muted">Skimming window {shortDate(c.window_start)}–{shortDate(c.window_end)}</span>
                <span className="skimmer__fact muted">Flagged {shortDate(c.detected_at)}</span>
              </button>
              {expanded && (
                <div className="skimmer__body">
                  <p className="small">
                    {c.victims.length} of {c.local_victims} local counterfeit victims shopped here that week, but only{' '}
                    {c.merchant_customers} of {c.local_customers} local cards did (p = {pValue(c.p_value)}).
                  </p>
                  <ul className="card-grid" aria-label="Cards to reissue">
                    {c.exposed_cards.map((card) => (
                      <li key={card} className={victims.has(card) ? 'mono is-victim' : 'mono'} title={victims.has(card) ? 'Confirmed victim' : 'Exposed'}>{card}</li>
                    ))}
                  </ul>
                  <p className="legend small"><span className="legend__swatch" /> Confirmed victim</p>
                  <button type="button" className="button button--quiet" onClick={() => download(c)}>Download reissue list (CSV)</button>
                </div>
              )}
            </li>
          )
        })}
      </ol>
    </section>
  )
}
