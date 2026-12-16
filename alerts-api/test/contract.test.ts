// The Python stream worker writes alerts; this API reads them. Both test suites
// check the same example document (contracts/alert.example.json), so a field
// renamed on one side fails CI on the other.
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { buildApp } from '../src/app.js'
import { feedbackEvent } from '../src/feedback.js'
import { LiveFeed } from '../src/liveFeed.js'
import { InMemoryAlertRepository } from '../src/repository.js'
import { ALERT_STATUSES, FRAUD_CATEGORIES, type Alert, type Compromise, type FeedbackEvent } from '../src/types.js'

const read = (name: string) => JSON.parse(readFileSync(new URL(`../../contracts/${name}`, import.meta.url), 'utf8'))
const example: Alert = read('alert.example.json')
const feedbackExample: FeedbackEvent = read('feedback.example.json')
const compromiseExample: Compromise = read('compromise.example.json')

describe('alert contract with the Python worker', () => {
  it('has every field the API relies on, with the right types', () => {
    expect(typeof example._id).toBe('string')
    expect(example._id).toBe(example.transaction_id)
    expect(ALERT_STATUSES).toContain(example.status)
    expect(['online', 'in_store']).toContain(example.channel)
    for (const key of ['amount', 'fraud_probability', 'threshold', 'latitude', 'longitude'] as const) {
      expect(typeof example[key]).toBe('number')
    }
    for (const key of ['created_at', 'updated_at', 'transaction_time'] as const) {
      expect(Number.isNaN(Date.parse(example[key]))).toBe(false)
    }
    expect(example.reasons.length).toBeGreaterThan(0)
    expect(Object.keys(example.reasons[0]).sort()).toEqual(['contribution', 'description', 'feature'])
  })

  it('works end to end through the API', async () => {
    const app = await buildApp({ repository: new InMemoryAlertRepository([example]), feed: new LiveFeed() })
    expect((await app.inject(`/alerts/${example._id}`)).json().card_id).toBe(example.card_id)
    const reasons = (await app.inject('/stats')).json().topReasons.map((r: { description: string }) => r.description)
    expect(reasons.sort()).toEqual(example.reasons.map((r) => r.description).sort())
    await app.close()
  })
})

describe('feedback contract with the Python compromise detector', () => {
  it('publishes exactly the fields the detector reads', () => {
    const event = feedbackEvent(example, { status: 'confirmed_fraud', analyst: 'ana', fraudCategory: 'counterfeit' }, new Date())
    expect(Object.keys(event).sort()).toEqual(Object.keys(feedbackExample).sort())
    expect(FRAUD_CATEGORIES).toContain(feedbackExample.fraud_category)
    expect(event.fraud_at).toBeCloseTo(Date.parse(example.transaction_time) / 1000)
  })
})

describe('compromise contract with the Python compromise detector', () => {
  it('serves detector documents as they are stored', async () => {
    expect(compromiseExample._id).toBe(compromiseExample.merchant_id)
    expect(compromiseExample.exposed_count).toBe(compromiseExample.exposed_cards.length)
    const app = await buildApp({ repository: new InMemoryAlertRepository([], [compromiseExample]), feed: new LiveFeed() })
    expect((await app.inject('/compromises')).json()[0].merchant_id).toBe(compromiseExample.merchant_id)
    await app.close()
  })
})
