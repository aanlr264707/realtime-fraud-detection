import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from './api'
import { applyReview, mergeLive, type Tab } from './lib/queue'
import { useLive, type LiveStatus } from './lib/useLive'
import type { Alert, AlertStats, Compromise, LiveMessage } from './types'
import { AlertDetail } from './views/AlertDetail'
import { InsightsView } from './views/InsightsView'
import { QueueView } from './views/QueueView'
import { SkimmersView } from './views/SkimmersView'

type View = 'queue' | 'skimmers' | 'insights'
const ANALYST_KEY = 'fraud-desk.analyst'
const FRESH_MS = 6000

function readAnalyst(): string {
  try {
    return localStorage.getItem(ANALYST_KEY) ?? ''
  } catch {
    return ''
  }
}

const STATUS_TEXT: Record<LiveStatus, string> = { live: 'Live', connecting: 'Connecting…', offline: 'Offline, retrying' }

export function App() {
  const [view, setView] = useState<View>('queue')
  const [tab, setTab] = useState<Tab>('open')
  const [alerts, setAlerts] = useState<Alert[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [selected, setSelected] = useState<Alert | null>(null)
  const [stats, setStats] = useState<AlertStats | null>(null)
  const [compromises, setCompromises] = useState<Compromise[]>([])
  const [fresh, setFresh] = useState<Set<string>>(new Set())
  const [analyst, setAnalyst] = useState(readAnalyst)
  const tabRef = useRef(tab)
  tabRef.current = tab

  const refreshStats = useCallback(() => { api.stats().then(setStats).catch(() => {}) }, [])

  useEffect(() => {
    let current = true
    setLoading(true)
    api.alerts({ status: tab === 'all' ? undefined : tab })
      .then((page) => { if (current) { setAlerts(page.items); setError(null) } })
      .catch((e: Error) => current && setError(e.message))
      .finally(() => current && setLoading(false))
    return () => { current = false }
  }, [tab])

  useEffect(() => {
    refreshStats()
    api.compromises().then(setCompromises).catch(() => {})
  }, [refreshStats])

  const markFresh = (id: string) => {
    setFresh((s) => new Set(s).add(id))
    setTimeout(() => setFresh((s) => { const next = new Set(s); next.delete(id); return next }), FRESH_MS)
  }

  const live = useLive((message: LiveMessage) => {
    if (message.type === 'alert') {
      setAlerts((list) => mergeLive(list, message.alert, tabRef.current))
      markFresh(message.alert._id)
      refreshStats()
    } else {
      setCompromises((list) => [message.compromise, ...list.filter((c) => c.merchant_id !== message.compromise.merchant_id)])
      markFresh(message.compromise.merchant_id)
    }
  })

  const select = async (id: string) => {
    const known = alerts.find((a) => a._id === id)
    if (known) setSelected(known)
    try {
      setSelected(await api.alert(id))
    } catch {
      // keep the list version
    }
  }

  const reviewed = (updated: Alert) => {
    setSelected(updated)
    setAlerts((list) => applyReview(list, updated, tab))
    refreshStats()
  }

  const rememberAnalyst = (name: string) => {
    setAnalyst(name)
    try {
      localStorage.setItem(ANALYST_KEY, name)
    } catch {
      // private mode: keep it for this visit only
    }
  }

  const freshSkimmers = compromises.filter((c) => fresh.has(c.merchant_id)).length

  return (
    <div className="shell">
      <a className="skip-link" href="#main">Skip to content</a>
      <nav className="rail" aria-label="Views">
        <p className="brand">Fraud desk</p>
        <ul>
          <li><button type="button" aria-current={view === 'queue'} onClick={() => setView('queue')}>
            Alert queue{stats && <span className="rail__count">{stats.byStatus.open}</span>}</button></li>
          <li><button type="button" aria-current={view === 'skimmers'} onClick={() => setView('skimmers')}>
            Suspected skimmers<span className={freshSkimmers ? 'rail__count is-new' : 'rail__count'}>{compromises.length}</span></button></li>
          <li><button type="button" aria-current={view === 'insights'} onClick={() => setView('insights')}>Model performance</button></li>
        </ul>
        <label className="analyst">
          <span>Reviewing as</span>
          <input value={analyst} onChange={(e) => rememberAnalyst(e.target.value)} placeholder="Your name" autoComplete="name" />
        </label>
        <p className={`live live--${live}`} role="status"><span className="live__dot" aria-hidden="true" />{STATUS_TEXT[live]}</p>
      </nav>

      <main id="main" className={view === 'queue' ? 'workspace workspace--split' : 'workspace'}>
        {view === 'queue' && (
          <>
            <QueueView alerts={alerts} stats={stats} tab={tab} onTab={(t) => { setTab(t); setSelected(null) }}
              selectedId={selected?._id ?? null} onSelect={select} fresh={fresh} loading={loading} error={error} />
            {selected
              ? <AlertDetail key={selected._id} alert={selected} analyst={analyst} onReviewed={reviewed} />
              : <aside className="case case--empty"><p>Select an alert to open its case file.</p></aside>}
          </>
        )}
        {view === 'skimmers' && <SkimmersView compromises={compromises} fresh={fresh} />}
        {view === 'insights' && <InsightsView stats={stats} />}
      </main>
    </div>
  )
}
