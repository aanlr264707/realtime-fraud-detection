import { money, merchantCategory, relativeTime } from '../lib/format'
import type { Tab } from '../lib/queue'
import type { Alert, AlertStats } from '../types'
import { RiskMeter } from '../components/RiskMeter'

const TABS: { tab: Tab; label: string }[] = [
  { tab: 'open', label: 'Open' },
  { tab: 'confirmed_fraud', label: 'Fraud' },
  { tab: 'false_positive', label: 'Cleared' },
  { tab: 'all', label: 'All' },
]

export function QueueView({ alerts, stats, tab, onTab, selectedId, onSelect, fresh, loading, error }: {
  alerts: Alert[]
  stats: AlertStats | null
  tab: Tab
  onTab: (tab: Tab) => void
  selectedId: string | null
  onSelect: (id: string) => void
  fresh: Set<string>
  loading: boolean
  error: string | null
}) {
  const count = (t: Tab) => !stats ? null : t === 'all' ? stats.total : stats.byStatus[t]
  return (
    <section className="queue" aria-label="Alert queue">
      <div className="tabs" role="tablist" aria-label="Filter by status">
        {TABS.map(({ tab: t, label }) => (
          <button key={t} role="tab" aria-selected={tab === t} className="tabs__tab" onClick={() => onTab(t)}>
            {label}{count(t) !== null && <span className="tabs__count">{count(t)}</span>}
          </button>
        ))}
      </div>
      {error && <p className="notice" role="alert">{error}</p>}
      {!error && !loading && alerts.length === 0 && (
        <p className="empty">{tab === 'open' ? 'Queue is clear. New alerts appear here as they are scored.' : 'Nothing here yet.'}</p>
      )}
      <ol className="ledger">
        {alerts.map((alert) => (
          <li key={alert._id}>
            <button type="button" className={['ledger__row', selectedId === alert._id && 'is-selected', fresh.has(alert._id) && 'is-fresh'].filter(Boolean).join(' ')}
              onClick={() => onSelect(alert._id)} aria-current={selectedId === alert._id}>
              <span className="ledger__amount">{money(alert.amount)}</span>
              <span className="ledger__what">
                {merchantCategory(alert.merchant_category)}
                <span className="ledger__channel">{alert.channel === 'online' ? 'online' : 'in store'}</span>
              </span>
              <span className="ledger__card mono">{alert.card_id}</span>
              <span className="ledger__reason">{alert.reasons[0]?.description ?? '–'}</span>
              <span className="ledger__score"><RiskMeter probability={alert.fraud_probability} threshold={alert.threshold} /></span>
              <span className="ledger__time">{relativeTime(alert.created_at)}</span>
            </button>
          </li>
        ))}
      </ol>
    </section>
  )
}
