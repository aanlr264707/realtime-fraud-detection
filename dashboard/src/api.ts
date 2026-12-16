import type { Alert, AlertPage, AlertStats, AlertStatus, Compromise, ReviewInput } from './types'

const BASE = `${import.meta.env.VITE_API_URL ?? ''}/api`

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message)
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(BASE + path, { ...init, headers: { 'Content-Type': 'application/json', ...init?.headers } })
  } catch {
    throw new ApiError("Can't reach the alerts API. Is it running on port 3000?", 0)
  }
  const body = await response.json().catch(() => null)
  if (!response.ok) {
    const issues = body?.error?.issues?.map((i: { path: string; message: string }) => `${i.path}: ${i.message}`).join('; ')
    throw new ApiError(issues || body?.error?.message || response.statusText, response.status)
  }
  return body as T
}

export const api = {
  alerts: (params: { status?: AlertStatus; cardId?: string; limit?: number }) => {
    const query = new URLSearchParams()
    if (params.status) query.set('status', params.status)
    if (params.cardId) query.set('cardId', params.cardId)
    query.set('limit', String(params.limit ?? 100))
    return request<AlertPage>(`/alerts?${query}`)
  },
  alert: (id: string) => request<Alert>(`/alerts/${encodeURIComponent(id)}`),
  review: (id: string, input: ReviewInput) =>
    request<Alert>(`/alerts/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify(input) }),
  stats: () => request<AlertStats>('/stats'),
  compromises: () => request<Compromise[]>('/compromises?limit=100'),
}

/** WebSocket URL for the live feed, relative to the page. */
export function liveUrl(): string {
  const { protocol, host } = window.location
  return `${protocol === 'https:' ? 'wss' : 'ws'}://${host}${BASE}/alerts/live`
}
