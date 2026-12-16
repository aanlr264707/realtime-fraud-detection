import type { FastifyInstance } from 'fastify'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { buildApp } from '../src/app.js'
import { InMemoryFeedbackPublisher } from '../src/feedback.js'
import { LiveFeed } from '../src/liveFeed.js'
import { InMemoryAlertRepository } from '../src/repository.js'
import type { Alert } from '../src/types.js'
import { makeAlert, makeCompromise } from './fixtures.js'

let app: FastifyInstance
let feed: LiveFeed
let feedback: InMemoryFeedbackPublisher

beforeEach(async () => {
  feed = new LiveFeed()
  feedback = new InMemoryFeedbackPublisher()
  const alerts = Array.from({ length: 12 }, (_, i) => makeAlert(i + 1))
  const compromises = [makeCompromise('m00001', 100), makeCompromise('m00002', 300)]
  app = await buildApp({ repository: new InMemoryAlertRepository(alerts, compromises), feed, feedback,
    now: () => new Date('2026-03-02T09:00:00Z') })
})
afterEach(async () => app.close())

describe('GET /alerts', () => {
  it('returns newest first with keyset pagination that never repeats or skips', async () => {
    const seen: string[] = []
    let cursor: string | null = null
    do {
      const url: string = `/alerts?limit=5${cursor ? `&cursor=${cursor}` : ''}`
      const page = (await app.inject(url)).json()
      seen.push(...page.items.map((a: Alert) => a._id))
      cursor = page.nextCursor
    } while (cursor)
    expect(seen).toHaveLength(12)
    expect(new Set(seen).size).toBe(12)
    expect(seen[0]).toBe('t00000012')
  })

  it('filters by status, card and minimum probability', async () => {
    const res = await app.inject('/alerts?cardId=c00001&minProbability=0.7')
    const items: Alert[] = res.json().items
    expect(items.length).toBeGreaterThan(0)
    expect(items.every((a) => a.card_id === 'c00001' && a.fraud_probability >= 0.7)).toBe(true)
  })

  it('rejects bad query parameters with the field name', async () => {
    const res = await app.inject('/alerts?status=maybe&limit=0')
    expect(res.statusCode).toBe(400)
    const paths = res.json().error.issues.map((i: { path: string }) => i.path)
    expect(paths).toEqual(expect.arrayContaining(['status', 'limit']))
    expect((await app.inject('/alerts?cursor=not-a-cursor')).statusCode).toBe(400)
  })
})

describe('reviewing alerts', () => {
  it('records the analyst decision with history', async () => {
    const res = await app.inject({ method: 'PATCH', url: '/alerts/t00000003', payload: { status: 'confirmed_fraud', analyst: 'ana', note: 'customer confirmed', fraudCategory: 'counterfeit' } })
    expect(res.statusCode).toBe(200)
    const alert: Alert = res.json()
    expect(alert.status).toBe('confirmed_fraud')
    expect(alert.fraud_category).toBe('counterfeit')
    expect(alert.updated_at).toBe('2026-03-02T09:00:00.000Z')
    expect(alert.history).toEqual([{ status: 'confirmed_fraud', analyst: 'ana', note: 'customer confirmed', fraudCategory: 'counterfeit', at: '2026-03-02T09:00:00.000Z' }])
    expect((await app.inject('/alerts/t00000003')).json().status).toBe('confirmed_fraud')
  })

  it('requires a fraud category to confirm fraud', async () => {
    const res = await app.inject({ method: 'PATCH', url: '/alerts/t00000003', payload: { status: 'confirmed_fraud', analyst: 'ana' } })
    expect(res.statusCode).toBe(400)
    expect(res.json().error.issues[0].path).toBe('fraudCategory')
  })

  it('publishes confirmed fraud to the feedback topic for the skimmer detector', async () => {
    await app.inject({ method: 'PATCH', url: '/alerts/t00000005', payload: { status: 'confirmed_fraud', analyst: 'ana', fraudCategory: 'counterfeit' } })
    await app.inject({ method: 'PATCH', url: '/alerts/t00000006', payload: { status: 'false_positive', analyst: 'ana' } })
    expect(feedback.published).toEqual([{
      type: 'fraud_confirmed', card_id: 'c00002', transaction_id: 't00000005', fraud_category: 'counterfeit',
      fraud_at: Date.parse('2026-03-01T12:00:00+00:00') / 1000, reported_at: Date.parse('2026-03-02T09:00:00Z') / 1000,
      source: 'analyst', analyst: 'ana',
    }])
  })

  it('clears the fraud category when an alert is reopened', async () => {
    await app.inject({ method: 'PATCH', url: '/alerts/t00000004', payload: { status: 'confirmed_fraud', analyst: 'ana', fraudCategory: 'lost_stolen' } })
    const reopened = (await app.inject({ method: 'PATCH', url: '/alerts/t00000004', payload: { status: 'open', analyst: 'ana' } })).json()
    expect(reopened.fraud_category).toBeUndefined()
    expect(reopened.history).toHaveLength(2)
  })

  it('validates the review body', async () => {
    const res = await app.inject({ method: 'PATCH', url: '/alerts/t00000003', payload: { status: 'fraud', analyst: '' } })
    expect(res.statusCode).toBe(400)
  })

  it('answers 404 for unknown alerts and routes', async () => {
    expect((await app.inject('/alerts/nope')).statusCode).toBe(404)
    expect((await app.inject({ method: 'PATCH', url: '/alerts/nope', payload: { status: 'open', analyst: 'x' } })).statusCode).toBe(404)
    expect((await app.inject('/nowhere')).json().error.status).toBe(404)
  })
})

describe('GET /stats', () => {
  it('reports counts and the precision analysts have measured', async () => {
    for (const [id, status] of [['t00000001', 'confirmed_fraud'], ['t00000002', 'confirmed_fraud'], ['t00000003', 'false_positive']] as const) {
      await app.inject({ method: 'PATCH', url: `/alerts/${id}`, payload: { status, analyst: 'ana', fraudCategory: 'card_not_present' } })
    }
    const stats = (await app.inject('/stats')).json()
    expect(stats.total).toBe(12)
    expect(stats.byStatus).toEqual({ open: 9, confirmed_fraud: 2, false_positive: 1 })
    expect(stats.reviewedPrecision).toBeCloseTo(0.667, 3)
    expect(stats.topReasons[0]).toEqual({ description: "Amount far above this card's usual spending", count: 12 })
    expect(stats.byCategory.map((c: { category: string }) => c.category).sort()).toEqual(['electronics', 'gift_cards'])
  })
})

describe('GET /compromises', () => {
  it('lists suspected skimmers, most recent first', async () => {
    const list = (await app.inject('/compromises?limit=5')).json()
    expect(list.map((c: { merchant_id: string }) => c.merchant_id)).toEqual(['m00002', 'm00001'])
    expect((await app.inject('/compromises?limit=0')).statusCode).toBe(400)
  })
})

describe('live feed', () => {
  it('pushes new alerts and suspected skimmers to WebSocket clients', async () => {
    await app.ready()
    const socket = await app.injectWS('/alerts/live')
    const messages: string[] = []
    const twoMessages = new Promise<void>((resolve) => socket.on('message', (data) => {
      messages.push(data.toString())
      if (messages.length === 2) resolve()
    }))
    expect(feed.size).toBe(1)
    feed.publish({ type: 'alert', alert: makeAlert(99) })
    feed.publish({ type: 'compromise', compromise: makeCompromise('m00077', 500) })
    await twoMessages
    expect(JSON.parse(messages[0])).toMatchObject({ type: 'alert', alert: { _id: 't00000099' } })
    expect(JSON.parse(messages[1])).toMatchObject({ type: 'compromise', compromise: { merchant_id: 'm00077' } })
    socket.terminate()
  })
})
