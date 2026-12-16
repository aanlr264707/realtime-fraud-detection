import { describe, expect, it } from 'vitest'
import type { Alert, Compromise } from '../types'
import { reissueCsv } from './csv'
import { money, pValue, relativeTime } from './format'
import { applyReview, mergeLive, riskBand } from './queue'

const alert = (id: string, status: Alert['status'] = 'open') => ({ _id: id, status }) as Alert

describe('queue', () => {
  it('adds live alerts on top without duplicates, only to matching tabs', () => {
    const list = [alert('a'), alert('b')]
    expect(mergeLive(list, alert('c'), 'open').map((a) => a._id)).toEqual(['c', 'a', 'b'])
    expect(mergeLive(list, alert('a'), 'open').map((a) => a._id)).toEqual(['a', 'b'])
    expect(mergeLive(list, alert('c'), 'confirmed_fraud')).toBe(list)
    expect(mergeLive(list, alert('c'), 'all')).toHaveLength(3)
  })

  it('drops reviewed alerts from tabs they no longer belong to', () => {
    const list = [alert('a'), alert('b')]
    expect(applyReview(list, alert('a', 'confirmed_fraud'), 'open').map((a) => a._id)).toEqual(['b'])
    expect(applyReview(list, alert('a', 'confirmed_fraud'), 'all')[0].status).toBe('confirmed_fraud')
  })

  it('bands risk by probability', () => {
    expect([0.85, 0.95, 0.99].map(riskBand)).toEqual(['elevated', 'high', 'severe'])
  })
})

describe('format', () => {
  it('formats money, relative times and p-values', () => {
    expect(money(1299.5)).toBe('$1,299.50')
    const now = new Date('2026-03-02T12:00:00Z')
    expect(relativeTime('2026-03-02T11:59:50Z', now)).toBe('just now')
    expect(relativeTime('2026-03-02T11:30:00Z', now)).toBe('30 min ago')
    expect(relativeTime('2026-02-28T12:00:00Z', now)).toBe('2 days ago')
    expect(pValue(6.4e-5)).toBe('6.4 × 10⁻⁵')
  })
})

describe('reissue CSV', () => {
  it('lists every exposed card and marks confirmed victims', () => {
    const csv = reissueCsv({ merchant_id: 'm1', victims: ['c1'], exposed_cards: ['c1', 'c2'] } as Compromise)
    expect(csv).toBe('card_id,merchant_id,reason\nc1,m1,confirmed victim\nc2,m1,exposed\n')
  })
})
