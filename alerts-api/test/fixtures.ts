import type { Alert, Compromise } from '../src/types.js'

export function makeAlert(n: number, overrides: Partial<Alert> = {}): Alert {
  const id = `t${String(n).padStart(8, '0')}`
  return {
    _id: id,
    transaction_id: id,
    card_id: `c${String(n % 3).padStart(5, '0')}`,
    merchant_id: 'm00042',
    merchant_category: n % 2 ? 'electronics' : 'gift_cards',
    amount: 100 + n,
    channel: 'online',
    latitude: 40.7,
    longitude: -74,
    transaction_time: '2026-03-01T12:00:00+00:00',
    fraud_probability: 0.5 + (n % 5) / 10,
    threshold: 0.6,
    model_version: 'fraudnet-test',
    reasons: [{ feature: 'amount_zscore', description: "Amount far above this card's usual spending", contribution: 1.2 }],
    status: 'open',
    created_at: `2026-03-01T12:00:${String(n).padStart(2, '0')}.000Z`,
    updated_at: `2026-03-01T12:00:${String(n).padStart(2, '0')}.000Z`,
    ...overrides,
  }
}

export function makeCompromise(merchantId: string, detectedAt: number): Compromise {
  return {
    _id: merchantId, merchant_id: merchantId, latitude: 39.95, longitude: -75.17,
    window_start: detectedAt - 900, window_end: detectedAt - 300, detected_at: detectedAt,
    victims: ['c1', 'c2', 'c3'], local_victims: 3, merchant_customers: 12, local_customers: 60,
    p_value: 6.4e-5, exposed_cards: ['c1', 'c2', 'c3', 'c4'], exposed_count: 4, status: 'open',
  }
}
