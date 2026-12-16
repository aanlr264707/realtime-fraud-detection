import type { Collection, Db, Filter } from 'mongodb'
import { decodeCursor, emptyStatusCounts, encodeCursor, reviewedPrecision, reviewUpdate, type AlertRepository } from './repository.js'
import type { Alert, AlertPage, AlertQuery, AlertStats, AlertStatus, Compromise, ReviewInput } from './types.js'

/** Alerts and suspected skimmers in MongoDB, written by the Python worker and compromise detector. */
export class MongoAlertRepository implements AlertRepository {
  private readonly collection: Collection<Alert>
  private readonly compromiseCollection: Collection<Compromise>

  constructor(db: Db) {
    this.collection = db.collection<Alert>('alerts')
    this.compromiseCollection = db.collection<Compromise>('compromises')
  }

  async compromises(limit: number): Promise<Compromise[]> {
    return this.compromiseCollection.find({}).sort({ detected_at: -1 }).limit(limit).toArray()
  }

  async ensureIndexes(): Promise<void> {
    await this.collection.createIndexes([
      { key: { status: 1, created_at: -1, _id: -1 } },
      { key: { card_id: 1, created_at: -1 } },
      { key: { fraud_probability: -1 } },
    ])
  }

  async list(query: AlertQuery): Promise<AlertPage> {
    const filter: Filter<Alert> = {}
    if (query.status) filter.status = query.status
    if (query.cardId) filter.card_id = query.cardId
    if (query.minProbability !== undefined) filter.fraud_probability = { $gte: query.minProbability }
    const after = query.cursor ? decodeCursor(query.cursor) : null
    if (after) {
      // Keyset pagination: strictly older than the last item of the previous page.
      filter.$or = [
        { created_at: { $lt: after.created_at } },
        { created_at: after.created_at, _id: { $lt: after._id } },
      ]
    }
    const docs = await this.collection.find(filter)
      .sort({ created_at: -1, _id: -1 })
      .limit(query.limit + 1)
      .toArray()
    const items = docs.slice(0, query.limit)
    return { items, nextCursor: docs.length > query.limit ? encodeCursor(items[items.length - 1]) : null }
  }

  async get(id: string): Promise<Alert | null> {
    return this.collection.findOne({ _id: id })
  }

  async review(id: string, input: ReviewInput, at: string): Promise<Alert | null> {
    const { event, fraudCategory } = reviewUpdate(input, at)
    return this.collection.findOneAndUpdate(
      { _id: id },
      fraudCategory
        ? { $set: { status: input.status, updated_at: at, fraud_category: fraudCategory }, $push: { history: event } }
        : { $set: { status: input.status, updated_at: at }, $unset: { fraud_category: '' }, $push: { history: event } },
      { returnDocument: 'after' },
    )
  }

  async stats(): Promise<AlertStats> {
    const [result] = await this.collection.aggregate<{
      total: { n: number }[]
      byStatus: { _id: AlertStatus; count: number }[]
      topReasons: { _id: string; count: number }[]
      byCategory: { _id: string; count: number; avg: number }[]
    }>([
      {
        $facet: {
          total: [{ $count: 'n' }],
          byStatus: [{ $group: { _id: '$status', count: { $sum: 1 } } }],
          topReasons: [
            { $unwind: '$reasons' },
            { $group: { _id: '$reasons.description', count: { $sum: 1 } } },
            { $sort: { count: -1, _id: 1 } },
            { $limit: 10 },
          ],
          byCategory: [
            { $group: { _id: '$merchant_category', count: { $sum: 1 }, avg: { $avg: '$fraud_probability' } } },
            { $sort: { count: -1, _id: 1 } },
          ],
        },
      },
    ]).toArray()
    const byStatus = emptyStatusCounts()
    for (const row of result.byStatus) byStatus[row._id] = row.count
    return {
      total: result.total[0]?.n ?? 0,
      byStatus,
      reviewedPrecision: reviewedPrecision(byStatus),
      topReasons: result.topReasons.map((r) => ({ description: r._id, count: r.count })),
      byCategory: result.byCategory.map((c) => ({
        category: c._id, count: c.count, avgProbability: Number(c.avg.toFixed(4)),
      })),
    }
  }
}
