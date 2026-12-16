// Shapes returned by the alerts API (alerts-api/src/types.ts).

export type AlertStatus = 'open' | 'confirmed_fraud' | 'false_positive'
export type FraudCategory = 'counterfeit' | 'card_not_present' | 'lost_stolen'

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

export interface AlertPage {
  items: Alert[]
  nextCursor: string | null
}

export interface AlertStats {
  total: number
  byStatus: Record<AlertStatus, number>
  reviewedPrecision: number | null
  topReasons: { description: string; count: number }[]
  byCategory: { category: string; count: number; avgProbability: number }[]
}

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

export type LiveMessage = { type: 'alert'; alert: Alert } | { type: 'compromise'; compromise: Compromise }

export interface ReviewInput {
  status: AlertStatus
  analyst: string
  note?: string
  fraudCategory?: FraudCategory
}
