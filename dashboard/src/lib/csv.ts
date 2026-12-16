import type { Compromise } from '../types'

/** The reissue list for a suspected skimmer, as CSV. */
export function reissueCsv(compromise: Compromise): string {
  const victims = new Set(compromise.victims)
  const rows = compromise.exposed_cards.map((card) => `${card},${compromise.merchant_id},${victims.has(card) ? 'confirmed victim' : 'exposed'}`)
  return ['card_id,merchant_id,reason', ...rows].join('\n') + '\n'
}
