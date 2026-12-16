// Demo mode: the real API with realistic data and a simulated live feed, no Kafka or MongoDB.
//
//   npm run demo        -> http://localhost:3000
//
// Data comes from the actual pipeline (fraud_engine/demo_data.py). Timestamps are
// shifted so the newest simulated moment is "now", and the newest alerts are held
// back and streamed in one at a time, like live traffic.
import { readFileSync } from 'node:fs'
import { buildApp } from './app.js'
import { InMemoryFeedbackPublisher } from './feedback.js'
import { LiveFeed } from './liveFeed.js'
import { InMemoryAlertRepository } from './repository.js'
import type { Alert, Compromise } from './types.js'

const port = Number(process.env.PORT ?? 3000)
const intervalMs = Number(process.env.DEMO_INTERVAL_MS ?? 4000)
const liveCount = Number(process.env.DEMO_LIVE_COUNT ?? 24)

function load<T>(name: string): T {
  return JSON.parse(readFileSync(new URL(`../demo/${name}.json`, import.meta.url), 'utf8')) as T
}

/** Move every timestamp so the simulation ends now (Unix seconds in, ISO strings shifted too). */
export function shiftData(alerts: Alert[], compromises: Compromise[], simEnd: number, now: Date) {
  const offset = now.getTime() / 1000 - simEnd
  const shiftIso = (iso: string) => new Date(Date.parse(iso) + offset * 1000).toISOString()
  const shiftedAlerts = alerts.map((a) => ({
    ...a,
    transaction_time: shiftIso(a.transaction_time),
    created_at: shiftIso(a.created_at),
    updated_at: shiftIso(a.updated_at),
    history: a.history?.map((h) => ({ ...h, at: shiftIso(h.at) })),
  }))
  const shiftedCompromises = compromises.map((c) => ({
    ...c, window_start: c.window_start + offset, window_end: c.window_end + offset, detected_at: c.detected_at + offset,
  }))
  return { alerts: shiftedAlerts, compromises: shiftedCompromises }
}

const meta = load<{ sim_end: number }>('meta')
const data = shiftData(load<Alert[]>('alerts'), load<Compromise[]>('compromises'), meta.sim_end, new Date())
const byTime = [...data.alerts].sort((a, b) => a.created_at.localeCompare(b.created_at))
const initial = byTime.slice(0, Math.max(0, byTime.length - liveCount))
const queued = byTime.slice(initial.length)

const repository = new InMemoryAlertRepository(initial, data.compromises)
const feed = new LiveFeed()
const feedback = new InMemoryFeedbackPublisher()
const app = await buildApp({ repository, feed, feedback, logger: true })
await app.listen({ port, host: '0.0.0.0' })
app.log.info(`demo mode: ${initial.length} alerts loaded, ${queued.length} will arrive live every ${intervalMs / 1000}s`)

const timer = setInterval(() => {
  const next = queued.shift()
  if (!next) return clearInterval(timer)
  // Re-time it as a transaction that just happened and was scored two seconds later.
  const now = Date.now()
  const created = new Date(now).toISOString()
  const alert = { ...next, transaction_time: new Date(now - 2000).toISOString(), created_at: created, updated_at: created }
  repository.add(alert)
  feed.publish({ type: 'alert', alert })
}, intervalMs)

for (const signal of ['SIGINT', 'SIGTERM'] as const) {
  process.once(signal, async () => {
    clearInterval(timer)
    if (feedback.published.length) app.log.info(`${feedback.published.length} fraud confirmations would have gone to Kafka`)
    await app.close()
    process.exit(0)
  })
}
