// Runs only when MONGO_URL is set (CI starts a MongoDB service container).
import { MongoClient } from 'mongodb'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { MongoAlertRepository } from '../src/mongoRepository.js'
import type { Alert, Compromise } from '../src/types.js'
import { makeAlert, makeCompromise } from './fixtures.js'

const url = process.env.MONGO_URL

describe.skipIf(!url)('MongoAlertRepository (real MongoDB)', () => {
  let client: MongoClient
  let repo: MongoAlertRepository
  let dbName: string

  beforeAll(async () => {
    client = new MongoClient(url!)
    await client.connect()
    dbName = `alerts_test_${Date.now()}`
    const db = client.db(dbName)
    await db.collection<Alert>('alerts').insertMany(Array.from({ length: 12 }, (_, i) => makeAlert(i + 1)))
    repo = new MongoAlertRepository(db)
    await repo.ensureIndexes()
  })
  afterAll(async () => {
    await client.db(dbName).dropDatabase()
    await client.close()
  })

  it('paginates newest first without gaps', async () => {
    const ids: string[] = []
    let cursor: string | undefined
    do {
      const page = await repo.list({ limit: 5, cursor })
      ids.push(...page.items.map((a) => a._id))
      cursor = page.nextCursor ?? undefined
    } while (cursor)
    expect(ids).toHaveLength(12)
    expect(ids[0]).toBe('t00000012')
  })

  it('reviews and aggregates', async () => {
    await repo.review('t00000001', { status: 'confirmed_fraud', analyst: 'ana', fraudCategory: 'counterfeit' }, '2026-03-02T09:00:00.000Z')
    await repo.review('t00000002', { status: 'false_positive', analyst: 'ana' }, '2026-03-02T09:01:00.000Z')
    const stats = await repo.stats()
    expect(stats.total).toBe(12)
    expect(stats.byStatus).toEqual({ open: 10, confirmed_fraud: 1, false_positive: 1 })
    expect(stats.reviewedPrecision).toBe(0.5)
    expect((await repo.get('t00000001'))?.history).toHaveLength(1)
    expect((await repo.get('t00000001'))?.fraud_category).toBe('counterfeit')
    const reopened = await repo.review('t00000001', { status: 'open', analyst: 'ana' }, '2026-03-02T09:02:00.000Z')
    expect(reopened?.fraud_category).toBeUndefined()
  })

  it('lists compromises newest first', async () => {
    const db = client.db(dbName)
    await db.collection<Compromise>('compromises').insertMany([makeCompromise('m1', 100), makeCompromise('m2', 200)])
    expect((await repo.compromises(10)).map((c) => c.merchant_id)).toEqual(['m2', 'm1'])
  })
})
