import websocket from '@fastify/websocket'
import Fastify, { type FastifyInstance } from 'fastify'
import { z } from 'zod'
import { feedbackEvent, InMemoryFeedbackPublisher, type FeedbackPublisher } from './feedback.js'
import type { LiveFeed } from './liveFeed.js'
import { decodeCursor, type AlertRepository } from './repository.js'
import { ALERT_STATUSES, FRAUD_CATEGORIES } from './types.js'

const listQuery = z.object({
  status: z.enum(ALERT_STATUSES).optional(),
  cardId: z.string().min(1).max(64).optional(),
  minProbability: z.coerce.number().min(0).max(1).optional(),
  limit: z.coerce.number().int().min(1).max(200).default(50),
  cursor: z.string().max(500).optional().refine((c) => c === undefined || decodeCursor(c) !== null, 'invalid cursor'),
})

const reviewBody = z.object({
  status: z.enum(ALERT_STATUSES),
  analyst: z.string().trim().min(1).max(100),
  note: z.string().trim().max(1000).optional(),
  fraudCategory: z.enum(FRAUD_CATEGORIES).optional(),
}).refine((body) => body.status !== 'confirmed_fraud' || body.fraudCategory !== undefined, {
  message: 'fraudCategory is required when confirming fraud', path: ['fraudCategory'],
})

const compromiseQuery = z.object({ limit: z.coerce.number().int().min(1).max(200).default(50) })

class BadRequest extends Error {
  constructor(readonly issues: { path: string; message: string }[]) {
    super('invalid request')
  }
}

function parse<T>(schema: z.ZodType<T>, input: unknown): T {
  const result = schema.safeParse(input)
  if (!result.success) {
    throw new BadRequest(result.error.issues.map((i) => ({ path: i.path.join('.'), message: i.message })))
  }
  return result.data
}

export interface AppOptions {
  repository: AlertRepository
  feed: LiveFeed
  feedback?: FeedbackPublisher
  logger?: boolean
  now?: () => Date
}

/** The analyst-facing API. Storage, the live feed and feedback publishing are injected, so tests need no MongoDB or Kafka. */
export async function buildApp({ repository, feed, feedback = new InMemoryFeedbackPublisher(), logger = false,
  now = () => new Date() }: AppOptions): Promise<FastifyInstance> {
  const app = Fastify({ logger })
  await app.register(websocket)

  app.setErrorHandler((error, _request, reply) => {
    if (error instanceof BadRequest) {
      return reply.status(400).send({ error: { status: 400, message: 'invalid request', issues: error.issues } })
    }
    const status = (error as { statusCode?: number }).statusCode ?? 500
    if (status >= 500) app.log.error(error)
    return reply.status(status).send({ error: { status, message: status >= 500 ? 'internal server error' : (error as Error).message } })
  })
  app.setNotFoundHandler((_request, reply) => reply.status(404).send({ error: { status: 404, message: 'not found' } }))

  app.get('/health', async () => ({ status: 'ok', liveClients: feed.size }))

  app.get('/alerts', async (request) => repository.list(parse(listQuery, request.query)))

  app.get('/alerts/live', { websocket: true }, (socket) => {
    const unsubscribe = feed.subscribe((message) => socket.send(JSON.stringify(message)))
    socket.on('close', unsubscribe)
  })

  app.get<{ Params: { id: string } }>('/alerts/:id', async (request, reply) => {
    const alert = await repository.get(request.params.id)
    return alert ?? reply.status(404).send({ error: { status: 404, message: 'alert not found' } })
  })

  app.patch<{ Params: { id: string } }>('/alerts/:id', async (request, reply) => {
    const input = parse(reviewBody, request.body)
    const at = now()
    const alert = await repository.review(request.params.id, input, at.toISOString())
    if (!alert) return reply.status(404).send({ error: { status: 404, message: 'alert not found' } })
    if (input.status === 'confirmed_fraud' && input.fraudCategory) {
      // Close the loop: the compromise detector learns from every confirmed counterfeit case.
      await feedback.publish(feedbackEvent(alert, { ...input, fraudCategory: input.fraudCategory }, at))
    }
    return alert
  })

  app.get('/stats', async () => repository.stats())

  app.get('/compromises', async (request) => repository.compromises(parse(compromiseQuery, request.query).limit))

  return app
}
