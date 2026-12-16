// Shape of an alert document. The Python stream worker writes these to the
// MongoDB `alerts` collection (fraud_engine/stream/alerts.py); this API reads
// and reviews them.

export const ALERT_STATUSES = ['open', 'confirmed_fraud', 'false_positive'] as const
export type AlertStatus = (typeof ALERT_STATUSES)[number]

/** How confirmed fraud is coded (card-network categories). Only counterfeit points at a skimmer. */
export const FRAUD_CATEGORIES = ['counterfeit', 'card_not_present', 'lost_stolen'] as const
export type FraudCategory = (typeof FRAUD_CATEGORIES)[number]

export interface Reason {
  feature: string
  description: string
  contribution: number
}

export interface ReviewEvent {
  status: AlertStatus
  analyst: string
  note?: string
  fraudCategory?: FraudCategory
  at: string
}

export interface Alert {
  _id: string
  transaction_id: string
  card_id: string
  merchant_id: string
  merchant_category: string
  amount: number
  channel: 'online' | 'in_store'
  latitude: number
  longitude: number
  transaction_time: string
  fraud_probability: number
  threshold: number
  model_version: string
  reasons: Reason[]
  status: AlertStatus
  fraud_category?: FraudCategory
  created_at: string
  updated_at: string
  history?: ReviewEvent[]
}

export interface AlertQuery {
  status?: AlertStatus
  cardId?: string
  minProbability?: number
  limit: number
  cursor?: string
}

export interface AlertPage {
  items: Alert[]
  nextCursor: string | null
}

export interface ReviewInput {
  status: AlertStatus
  analyst: string
  note?: string
  fraudCategory?: FraudCategory
}

/**
 * Published to `fraud.feedback` when an analyst confirms fraud. The Python
 * compromise detector consumes it (contracts/feedback.example.json).
 */
export interface FeedbackEvent {
  type: 'fraud_confirmed'
  card_id: string
  transaction_id: string
  fraud_category: FraudCategory
  fraud_at: number
  reported_at: number
  source: 'analyst' | 'chargeback'
  analyst: string | null
}

/** A suspected skimmer found by the compromise detector (contracts/compromise.example.json). */
export interface Compromise {
  _id: string
  merchant_id: string
  latitude: number
  longitude: number
  window_start: number
  window_end: number
  detected_at: number
  victims: string[]
  local_victims: number
  merchant_customers: number
  local_customers: number
  p_value: number
  exposed_cards: string[]
  exposed_count: number
  status: string
}

export interface AlertStats {
  total: number
  byStatus: Record<AlertStatus, number>
  /** Share of reviewed alerts that analysts confirmed as fraud: the model's precision measured in production. */
  reviewedPrecision: number | null
  topReasons: { description: string; count: number }[]
  byCategory: { category: string; count: number; avgProbability: number }[]
}
