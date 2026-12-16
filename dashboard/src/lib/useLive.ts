import { useEffect, useRef, useState } from 'react'
import { liveUrl } from '../api'
import type { LiveMessage } from '../types'

export type LiveStatus = 'connecting' | 'live' | 'offline'

/** Subscribe to the alerts API's WebSocket feed, reconnecting with backoff. */
export function useLive(onMessage: (message: LiveMessage) => void): LiveStatus {
  const [status, setStatus] = useState<LiveStatus>('connecting')
  const handler = useRef(onMessage)
  handler.current = onMessage

  useEffect(() => {
    let socket: WebSocket | null = null
    let retry: ReturnType<typeof setTimeout> | undefined
    let attempts = 0
    let closed = false

    const connect = () => {
      setStatus('connecting')
      socket = new WebSocket(liveUrl())
      socket.onopen = () => {
        attempts = 0
        setStatus('live')
      }
      socket.onmessage = (event) => {
        try {
          handler.current(JSON.parse(event.data) as LiveMessage)
        } catch {
          // ignore malformed frames
        }
      }
      socket.onclose = () => {
        if (closed) return
        setStatus('offline')
        retry = setTimeout(connect, Math.min(15_000, 1000 * 2 ** attempts++))
      }
    }
    connect()
    return () => {
      closed = true
      clearTimeout(retry)
      socket?.close()
    }
  }, [])

  return status
}
