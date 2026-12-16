import type { Alert, AlertStatus } from '../types'

export type Tab = AlertStatus | 'all'

/**
 * Put a live alert into the visible list: newest first, no duplicates,
 * and only if it belongs on the current tab.
 */
export function mergeLive(list: Alert[], alert: Alert, tab: Tab): Alert[] {
  if (tab !== 'all' && alert.status !== tab) return list
  return [alert, ...list.filter((a) => a._id !== alert._id)]
}

/** Replace a reviewed alert, or drop it if it no longer belongs on the tab. */
export function applyReview(list: Alert[], updated: Alert, tab: Tab): Alert[] {
  if (tab !== 'all' && updated.status !== tab) return list.filter((a) => a._id !== updated._id)
  return list.map((a) => (a._id === updated._id ? updated : a))
}

/** Risk band used for colour and wording, by probability. */
export function riskBand(probability: number): 'severe' | 'high' | 'elevated' {
  if (probability >= 0.98) return 'severe'
  if (probability >= 0.9) return 'high'
  return 'elevated'
}
