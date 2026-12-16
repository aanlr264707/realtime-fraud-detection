import type { Alert, AlertPage, AlertQuery, AlertStats, AlertStatus, Compromise, ReviewInput } from './types.js'
import { ALERT_STATUSES } from './types.js'

/** Storage for alerts and suspected skimmers. MongoDB in production, in-memory in tests and demo mode. */
export interface AlertRepository {
  list(query: AlertQuery): Promise<AlertPage>
  get(id: string): Promise<Alert | null>
  review(id: string, input: ReviewInput, at: string): Promise<Alert | null>
  stats(): Promise<AlertStats>
  compromises(limit: number): Promise<Compromise[]>
}

/** The fields a review writes onto the alert (and its history entry). */
export function reviewUpdate(input: ReviewInput, at: string) {
  const fraudCategory = input.status === 'confirmed_fraud' ? input.fraudCategory : undefined
  const event = { status: input.status, analyst: input.analyst, at,
    ...(input.note ? { note: input.note } : {}), ...(fraudCategory ? { fraudCategory } : {}) }
  return { event, fraudCategory }
}

/** Newest first: by created_at, then _id, both descending. */
export function compareNewestFirst(a: Pick<Alert, 'created_at' | '_id'>, b: Pick<Alert, 'created_at' | '_id'>): number {
  if (a.created_at !== b.created_at) return a.created_at < b.created_at ? 1 : -1
  return a._id < b._id ? 1 : a._id > b._id ? -1 : 0
}

/** Opaque keyset-pagination cursor: the (created_at, _id) of the last item on a page. */
export function encodeCursor(alert: Pick<Alert, 'created_at' | '_id'>): string {
  return Buffer.from(JSON.stringify([alert.created_at, alert._id])).toString('base64url')
}

export function decodeCursor(cursor: string): { created_at: string; _id: string } | null {
  try {
    const value = JSON.parse(Buffer.from(cursor, 'base64url').toString('utf8'))
    if (Array.isArray(value) && value.length === 2 && value.every((v) => typeof v === 'string')) {
      return { created_at: value[0], _id: value[1] }
    }
  } catch {
    // fall through
  }
  return null
}

export function emptyStatusCounts(): Record<AlertStatus, number> {
  return Object.fromEntries(ALERT_STATUSES.map((s) => [s, 0])) as Record<AlertStatus, number>
}

export function reviewedPrecision(byStatus: Record<AlertStatus, number>): number | null {
  const reviewed = byStatus.confirmed_fraud + byStatus.false_positive
  return reviewed === 0 ? null : Number((byStatus.confirmed_fraud / reviewed).toFixed(3))
}

export class InMemoryAlertRepository implements AlertRepository {
  private readonly alerts = new Map<string, Alert>()
  private readonly skimmers: Compromise[]

  constructor(alerts: Alert[] = [], compromises: Compromise[] = []) {
    for (const alert of alerts) this.alerts.set(alert._id, structuredClone(alert))
    this.skimmers = structuredClone(compromises)
  }

  /** Insert an alert (demo mode's live feed). */
  add(alert: Alert): void {
    this.alerts.set(alert._id, structuredClone(alert))
  }

  /** Insert a suspected skimmer (demo mode's live feed). */
  addCompromise(compromise: Compromise): void {
    this.skimmers.push(structuredClone(compromise))
  }

  async compromises(limit: number): Promise<Compromise[]> {
    return structuredClone([...this.skimmers].sort((a, b) => b.detected_at - a.detected_at).slice(0, limit))
  }

  async list(query: AlertQuery): Promise<AlertPage> {
    const after = query.cursor ? decodeCursor(query.cursor) : null
    const matches = [...this.alerts.values()]
      .filter((a) => !query.status || a.status === query.status)
      .filter((a) => !query.cardId || a.card_id === query.cardId)
      .filter((a) => query.minProbability === undefined || a.fraud_probability >= query.minProbability)
      .filter((a) => !after || compareNewestFirst(a, after) > 0)
      .sort(compareNewestFirst)
    const items = matches.slice(0, query.limit)
    const nextCursor = matches.length > query.limit ? encodeCursor(items[items.length - 1]) : null
    return { items: items.map((a) => structuredClone(a)), nextCursor }
  }

  async get(id: string): Promise<Alert | null> {
    const alert = this.alerts.get(id)
    return alert ? structuredClone(alert) : null
  }

  async review(id: string, input: ReviewInput, at: string): Promise<Alert | null> {
    const alert = this.alerts.get(id)
    if (!alert) return null
    const { event, fraudCategory } = reviewUpdate(input, at)
    alert.status = input.status
    alert.updated_at = at
    if (fraudCategory) alert.fraud_category = fraudCategory
    else delete alert.fraud_category
    alert.history = [...(alert.history ?? []), event]
    return structuredClone(alert)
  }

  async stats(): Promise<AlertStats> {
    const all = [...this.alerts.values()]
    const byStatus = emptyStatusCounts()
    const reasons = new Map<string, number>()
    const categories = new Map<string, { count: number; sum: number }>()
    for (const alert of all) {
      byStatus[alert.status] += 1
      for (const reason of alert.reasons) reasons.set(reason.description, (reasons.get(reason.description) ?? 0) + 1)
      const entry = categories.get(alert.merchant_category) ?? { count: 0, sum: 0 }
      categories.set(alert.merchant_category, { count: entry.count + 1, sum: entry.sum + alert.fraud_probability })
    }
    return {
      total: all.length,
      byStatus,
      reviewedPrecision: reviewedPrecision(byStatus),
      topReasons: [...reasons].map(([description, count]) => ({ description, count }))
        .sort((a, b) => b.count - a.count || a.description.localeCompare(b.description)).slice(0, 10),
      byCategory: [...categories].map(([category, { count, sum }]) => ({
        category, count, avgProbability: Number((sum / count).toFixed(4)),
      })).sort((a, b) => b.count - a.count || a.category.localeCompare(b.category)),
    }
  }
}
