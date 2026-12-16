import { MongoClient } from 'mongodb'
import { buildApp } from './app.js'
import { InMemoryFeedbackPublisher, KafkaFeedbackPublisher, type FeedbackPublisher } from './feedback.js'
import { LiveFeed, startKafkaFeed } from './liveFeed.js'
import { MongoAlertRepository } from './mongoRepository.js'

const port = Number(process.env.PORT ?? 3000)
const mongoUrl = process.env.MONGO_URL ?? 'mongodb://localhost:27017'
const database = process.env.MONGO_DB ?? 'fraud'
const brokers = (process.env.KAFKA_BROKERS ?? '').split(',').map((b) => b.trim()).filter(Boolean)
const topics = {
  alerts: process.env.ALERTS_TOPIC ?? 'fraud.alerts',
  compromised: process.env.COMPROMISED_TOPIC ?? 'merchant.compromised',
  feedback: process.env.FEEDBACK_TOPIC ?? 'fraud.feedback',
}

const client = new MongoClient(mongoUrl, { serverSelectionTimeoutMS: 10_000 })
await client.connect()
const repository = new MongoAlertRepository(client.db(database))
await repository.ensureIndexes()

const feed = new LiveFeed()
const stopFeed = brokers.length ? await startKafkaFeed(brokers, topics, feed) : async () => {}
const kafkaFeedback = brokers.length ? await KafkaFeedbackPublisher.connect(brokers, topics.feedback) : null
const feedback: FeedbackPublisher = kafkaFeedback ?? new InMemoryFeedbackPublisher()

const app = await buildApp({ repository, feed, feedback, logger: true })
await app.listen({ port, host: '0.0.0.0' })
if (!brokers.length) app.log.warn('KAFKA_BROKERS not set: live feed and fraud feedback are disabled')

for (const signal of ['SIGINT', 'SIGTERM'] as const) {
  process.once(signal, async () => {
    await app.close()
    await stopFeed()
    await kafkaFeedback?.close()
    await client.close()
    process.exit(0)
  })
}
