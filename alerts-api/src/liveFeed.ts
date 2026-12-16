import { Kafka, logLevel } from 'kafkajs'
import type { Alert, Compromise } from './types.js'

export type LiveMessage = { type: 'alert'; alert: Alert } | { type: 'compromise'; compromise: Compromise }
type Listener = (message: LiveMessage) => void

/** Fan-out of new alerts and suspected skimmers to every connected WebSocket client. */
export class LiveFeed {
  private readonly listeners = new Set<Listener>()

  subscribe(listener: Listener): () => void {
    this.listeners.add(listener)
    return () => this.listeners.delete(listener)
  }

  publish(message: LiveMessage): void {
    for (const listener of this.listeners) listener(message)
  }

  get size(): number {
    return this.listeners.size
  }
}

/**
 * Consume `fraud.alerts` and `merchant.compromised` and push them into the live feed.
 * Every API instance uses its own consumer group, so each one sees every message.
 */
export async function startKafkaFeed(brokers: string[], topics: { alerts: string; compromised: string },
  feed: LiveFeed): Promise<() => Promise<void>> {
  const kafka = new Kafka({ clientId: 'fraud-alerts-api', brokers, logLevel: logLevel.WARN })
  const consumer = kafka.consumer({ groupId: `alerts-api-${process.pid}-${Date.now()}` })
  await consumer.connect()
  await consumer.subscribe({ topics: [topics.alerts, topics.compromised], fromBeginning: false })
  await consumer.run({
    eachMessage: async ({ topic, message }) => {
      if (!message.value) return
      try {
        const value = JSON.parse(message.value.toString())
        feed.publish(topic === topics.compromised ? { type: 'compromise', compromise: value as Compromise }
          : { type: 'alert', alert: value as Alert })
      } catch {
        // ignore malformed messages; the Python services only publish valid JSON
      }
    },
  })
  return () => consumer.disconnect()
}
