import { Kafka, logLevel, type Producer } from 'kafkajs'
import type { Alert, FeedbackEvent, ReviewInput } from './types.js'

/** Where analyst fraud confirmations go: Kafka in production, memory in tests and demo mode. */
export interface FeedbackPublisher {
  publish(event: FeedbackEvent): Promise<void>
}

export class InMemoryFeedbackPublisher implements FeedbackPublisher {
  readonly published: FeedbackEvent[] = []

  async publish(event: FeedbackEvent): Promise<void> {
    this.published.push(event)
  }
}

/** Publishes to `fraud.feedback`, keyed by card id, for the compromise detector. */
export class KafkaFeedbackPublisher implements FeedbackPublisher {
  constructor(private readonly producer: Producer, private readonly topic: string) {}

  static async connect(brokers: string[], topic: string): Promise<KafkaFeedbackPublisher> {
    const kafka = new Kafka({ clientId: 'fraud-alerts-api-feedback', brokers, logLevel: logLevel.WARN })
    const producer = kafka.producer({ idempotent: true })
    await producer.connect()
    return new KafkaFeedbackPublisher(producer, topic)
  }

  async publish(event: FeedbackEvent): Promise<void> {
    await this.producer.send({ topic: this.topic, messages: [{ key: event.card_id, value: JSON.stringify(event) }] })
  }

  async close(): Promise<void> {
    await this.producer.disconnect()
  }
}

/**
 * The feedback event for an alert an analyst just confirmed as fraud.
 * Times are Unix seconds, like everything the Python services produce.
 */
export function feedbackEvent(alert: Alert, input: ReviewInput & { fraudCategory: NonNullable<ReviewInput['fraudCategory']> }, at: Date): FeedbackEvent {
  return {
    type: 'fraud_confirmed',
    card_id: alert.card_id,
    transaction_id: alert.transaction_id,
    fraud_category: input.fraudCategory,
    fraud_at: Date.parse(alert.transaction_time) / 1000,
    reported_at: at.getTime() / 1000,
    source: 'analyst',
    analyst: input.analyst,
  }
}
