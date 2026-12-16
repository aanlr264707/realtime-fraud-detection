import type { FraudCategory } from '../types'

export function money(amount: number): string {
  return amount.toLocaleString('en-US', { style: 'currency', currency: 'USD' })
}

export function percent(value: number, digits = 1): string {
  return `${(value * 100).toFixed(digits)}%`
}

/** "just now", "4 min ago", "3 h ago", "2 days ago". */
/** Model scores saturate near 1; say "> 99.9%" rather than a misleading "100.0%". */
export function score(probability: number): string {
  return probability >= 0.9995 ? '> 99.9%' : percent(probability)
}

export function relativeTime(iso: string, now: Date = new Date()): string {
  const seconds = Math.max(0, (now.getTime() - Date.parse(iso)) / 1000)
  if (seconds < 45) return 'just now'
  if (seconds < 3600) return `${Math.round(seconds / 60)} min ago`
  if (seconds < 86_400) return `${Math.round(seconds / 3600)} h ago`
  const days = Math.round(seconds / 86_400)
  return `${days} day${days === 1 ? '' : 's'} ago`
}

export function dateTime(value: string | number): string {
  const date = typeof value === 'number' ? new Date(value * 1000) : new Date(value)
  return date.toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })
}

export function shortDate(seconds: number): string {
  return new Date(seconds * 1000).toLocaleDateString('en-US', { month: 'short', day: 'numeric' })
}

export const CATEGORY_LABELS: Record<FraudCategory, string> = {
  counterfeit: 'Counterfeit (copied card)',
  card_not_present: 'Card not present (online)',
  lost_stolen: 'Lost or stolen card',
}

export const CATEGORY_SHORT: Record<FraudCategory, string> = {
  counterfeit: 'Counterfeit',
  card_not_present: 'Card not present',
  lost_stolen: 'Lost or stolen',
}

export function merchantCategory(name: string): string {
  return name.replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase())
}

/** Scientific notation for tiny p-values: 6.4e-5 -> "6.4 × 10⁻⁵". */
export function pValue(p: number): string {
  if (p === 0) return '< 10⁻¹⁵'
  const exponent = Math.floor(Math.log10(p))
  const mantissa = p / 10 ** exponent
  const superscript = String(exponent).replace(/-/g, '⁻').replace(/\d/g, (d) => '⁰¹²³⁴⁵⁶⁷⁸⁹'[Number(d)])
  return `${mantissa.toFixed(1)} × 10${superscript}`
}
