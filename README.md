# Real-Time Fraud Detection Platform

> **Status: in progress.** The streaming pipeline, the model, skimmer detection, both APIs and the analyst dashboard
> work and are tested. The [roadmap](#roadmap) lists what's next.

An event-driven system that catches card fraud two ways:

- **Per transaction, as it happens.** Transactions stream through **Kafka**, a **PyTorch** model scores each one in
  under a millisecond, and alerts with plain-language reason codes land in **MongoDB**.
- **Per merchant, from analyst feedback.** When analysts confirm counterfeit fraud, a detector finds the shop where the
  victims' cards were copied (a skimmer) and lists every exposed card for reissue, before the copies are spent.

Analysts work in a **React** dashboard backed by a **Node.js + TypeScript** API with a live WebSocket feed.

**Stack:** Python · PyTorch · FastAPI · Kafka · MongoDB · Node.js · TypeScript · Fastify · React · Vite · pandas ·
scikit-learn · AWS S3 · Docker · nginx · GitHub Actions

![Fraud desk dashboard: the alert queue as a ledger, with a case file stamped "Fraud, lost or stolen"](docs/dashboard-queue.png)

## Architecture

```mermaid
flowchart LR
    SIM[Transaction simulator<br/>or payment switch] -->|keyed by card_id| T[(Kafka<br/>transactions)]
    T --> W[Stream workers<br/>features + PyTorch FraudNet<br/>+ reason codes]
    W -->|every score| S[(Kafka<br/>transactions.scored)]
    W -->|alerts| A[(Kafka<br/>fraud.alerts)]
    W -->|alerts, idempotent| DB[(MongoDB)]
    W -->|malformed events| DLQ[(Kafka<br/>transactions.dlq)]
    DB <--> API[Node.js alerts API<br/>REST + WebSocket]
    A --> API
    API <--> UI[React dashboard]
    UI -->|analyst confirms fraud<br/>+ category| API
    API -->|confirmed fraud| FB[(Kafka<br/>fraud.feedback)]
    CB[Chargebacks] --> FB
    FB --> D[Skimmer detector]
    T -->|in-store visits| D
    D -->|suspected skimmer<br/>+ cards to reissue| C[(Kafka<br/>merchant.compromised)]
    D --> DB
    C --> API
    S3[(S3 model registry)] -.->|model bundle| W
```

| Component | Tech | What it does |
|---|---|---|
| `fraud_engine/` simulator | Python, NumPy | Realistic card traffic with labelled fraud patterns, compromised terminals (skimmers) and delayed chargebacks |
| `fraud_engine/` features | Python | Per-card streaming features: velocity, spend z-score, distance from home, travel speed, card-testing probes |
| `fraud_engine/` model | PyTorch | Category embedding + MLP, imbalance-weighted loss, threshold tuned on validation |
| `fraud_engine/` scoring API | FastAPI | `POST /v1/score` with reason codes, p50 1.5 ms over HTTP |
| `fraud_engine/` stream worker | confluent-kafka, pymongo | Consumes `transactions`, writes scores, alerts and dead letters |
| `fraud_engine/` skimmer detector | Python, Kafka, MongoDB | Common-point-of-purchase test on confirmed counterfeit fraud; publishes suspected skimmers and reissue lists |
| `alerts-api/` | Node.js, TypeScript, Fastify, zod | Analyst API: page and filter alerts, record decisions, publish fraud feedback, stats, skimmers, live WebSocket feed |
| `dashboard/` | React, TypeScript, Vite | Fraud desk: live alert queue, case files with reason codes, review decisions, suspected skimmers, model performance |
| registry | boto3 / AWS S3 | Versioned model bundles with a `latest` pointer |

## Results

Trained on 60 simulated days (5,000 cards, 536,786 transactions, 0.35% fraud). Split **by time**: days 0–39 train,
40–49 validation (early stopping and the alert threshold), **50–59 test** (89,318 transactions, never seen in training).

| Model | PR-AUC | Precision | Recall | F1 | Alert rate | Fraud $ caught |
|---|---|---|---|---|---|---|
| **FraudNet (PyTorch)** | **0.851** | **0.932** | **0.795** | **0.858** | 0.30% | 90.5% |
| Logistic regression (same features) | 0.524 | 0.637 | 0.433 | 0.515 | 0.24% | 46.8% |
| Rules engine (amount, distance, card testing) | – | 0.051 | 0.859 | 0.097 | 5.86% | 95.7% |

Recall by fraud pattern:

| Pattern | FraudNet | Logistic regression | Rules |
|---|---|---|---|
| Card testing (tiny probes, then a cash-out) | 1.00 | 0.78 | 1.00 |
| Stolen card spree (distant city) | 0.92 | 0.30 | 1.00 |
| Account takeover (online, new merchants, night) | 0.93 | 0.41 | 1.00 |
| Cloned card (impossible travel) | 0.54 | 0.21 | 0.92 |
| **Local skimming (owner's city, normal amounts)** | **0.00** | 0.00 | 0.02 |

What this shows:

- Compared with logistic regression, the network finds about **84% more fraud** (about 248 vs 135 of the 312 fraudulent
  test transactions) while raising about **a quarter of the false alerts** (about 18 vs 77).
- The rules engine catches a little more, but it sends analysts about 20x more alerts, and **95% of them are false**.
- **No per-transaction model catches local skimming.** A copied card used in its owner's own city at normal amounts looks
  normal from that card's history. It takes a different approach, described next.

The data is simulated (real fraud data is private), so these numbers show how the approaches compare and that the
pipeline works, not real-world performance. Reproduce with `make train`. The full report is in
`fraud_engine/reports/metrics.json`.

## Catching local skimming

A skimmer copies cards at one terminal, such as a gas pump. Days later the copies are spent in the owner's city at
normal amounts. Each fraudulent transaction looks ordinary, but the victims have one thing in common: **where they
shopped before the fraud started.**

**What didn't work: a cross-card feature inside the model.** I first gave every transaction a "common point of purchase"
feature: how many confirmed victims had recently shopped at the same merchants as this card. Even the time-aware version
(victims at the same merchant within 7 days of this card) caught **0% of skimming** at the alert threshold, and only 26%
at a 2% alert budget. The reason: each skimmer exposes about 3x as many cards as end up defrauded, so most cards with a
high value are healthy. The signal is real, but it identifies a **merchant**, not a transaction, so I removed the
feature and moved detection to the merchant level.

**What works: a statistical test per merchant, driven by confirmed fraud.** When an analyst confirms fraud they must say
how it happened (counterfeit, card not present, or lost/stolen). Confirmations and chargebacks go to Kafka
(`fraud.feedback`), and the detector:

1. takes each **counterfeit** victim's in-store visits in the 21 days before their fraud, in 7-day windows;
2. counts *k*, the local counterfeit victims (within 60 km) who visited a merchant in that window, out of *L* local
   victims;
3. compares with the merchant's normal traffic: *share* = the merchant's distinct customers ÷ all active local cards that
   week. For an innocent merchant, *k* ~ Binomial(*L*, *share*);
4. flags the merchant when P(X ≥ *k*) < α, publishes it to `merchant.compromised`, stores it in MongoDB, and lists every
   card that shopped there during the window for reissue.

Testing against each merchant's own traffic is what keeps busy merchants (the supermarket everyone uses) from being
flagged. Earlier versions that only counted victims flagged 140 to 590 innocent merchants.

Replaying the 60-day simulation (10 skimmers, 95 victim cards, $46,298 of skimming fraud) with `make skimmers`:

| α | Skimmers found | False flags | Cards reissued | Victims' cards reissued | Skimming $ prevented |
|---|---|---|---|---|---|
| 1e-3 | 6 / 10 | 16 | 661 | 78 / 95 | 51% |
| **1e-4 (default)** | **6 / 10** | **2** | **439** | **77 / 95** | **28%** |
| 1e-5 | 5 / 10 | 0 | 319 | 59 / 95 | 12% |

At the default, the two false flags were 5 km and 20 km from a real skimmer, and detection came a median of 11 days after the
skimmer was installed. "Prevented" counts skimming fraud on reissued cards after the moment of detection. Choosing α is a
business decision: 1e-3 prevents almost twice the losses but sends 16 innocent merchants for investigation. Full report:
`fraud_engine/reports/compromise.json`.

### Performance

| Measurement | Result |
|---|---|
| Stream worker throughput (one CPU thread, scoring only, excludes Kafka/MongoDB I/O) | ~11,000 transactions/s |
| Model + features, in process | p50 0.06 ms, p99 0.16 ms |
| `POST /v1/score` over HTTP (uvicorn, sequential) | p50 1.5 ms, p99 3.0 ms |

## The dashboard

A fraud desk for analysts. The queue is a ledger of open alerts that fills in live over the WebSocket. Opening an alert
shows its case file: the model's score against the alert threshold, the reasons it was flagged, the transaction, and the
card's other alerts. A decision is stamped on the case, and a counterfeit confirmation feeds the skimmer detector.

| Suspected skimmers | Model performance |
|---|---|
| ![Suspected skimmers with exposed cards and a reissue list download](docs/dashboard-skimmers.png) | ![Precision measured by analysts, top reasons and alerts by category](docs/dashboard-insights.png) |

- **Suspected skimmers**: each flagged merchant with its victims, the evidence (p-value, victims vs normal traffic), the
  exposed cards with confirmed victims marked, and a CSV reissue list.
- **Model performance**: precision as measured by analyst decisions, top reasons and alerts by merchant category.
- Works on narrow screens, keyboard accessible, respects reduced-motion settings.

## Design decisions

- **One feature implementation for training and serving.** The same `FeatureStore` replays history to build the training
  set and processes live events, so there is no training/serving skew. Every feature uses only the card's *past*
  transactions, and tests check that the current transaction never leaks into its own features.
- **Time-based split, not random.** A random split would let the model see each card's future and overstate accuracy.
- **Kafka partitioned by `card_id`.** All of a card's events land on one partition, in order, so one worker owns each
  card's state. Throughput scales by adding workers to the consumer group (`docker compose up --scale worker=3`).
- **At-least-once delivery with idempotent writes.** Offsets are committed only after outputs are flushed. Alerts use
  the transaction id as the MongoDB `_id` and are written with `$setOnInsert`, so a redelivery can neither duplicate an
  alert nor reset an analyst's review. Suspected skimmers are stored the same way. Tested.
- **Dead-letter topic.** Malformed events go to `transactions.dlq` with the validation error instead of crashing the
  worker.
- **Threshold chosen on validation, reported on test.** Choosing the cut-off on the test data would inflate results.
- **Reason codes on every alert** (gradient × input attribution), worded by direction: a $2 card-testing probe is
  reported as *"Very small amount, typical of card testing"*, never as a large amount. Tested.
- **Analyst decisions are structured feedback.** Confirming fraud requires a category, validated by the API, because the
  skimmer detector needs to know which cases were counterfeit. Every decision is kept in the alert's history.
- **Safe model loading.** Bundles are weights plus JSON metadata, loaded with `torch.load(weights_only=True)`, so a
  tampered model file can't run code.
- **Cross-language contract tests.** Python and TypeScript exchange alerts, fraud feedback and suspected skimmers
  through Kafka and MongoDB. Both test suites check the same example documents in `contracts/`.
- **Keyset pagination** in the alerts API (cursor on `created_at`, `_id`), so pages stay fast and consistent while new
  alerts arrive.

## Run it

### Demo: dashboard with real pipeline output (no Kafka or MongoDB)

Needs Node 20+.

```bash
cd alerts-api && npm install && npm run demo        # API on :3000, new alerts arrive every 4 s
cd dashboard && npm install && npm run dev          # in another terminal: http://localhost:5173
```

The demo data comes from the real pipeline (simulator → stream worker with the trained model → skimmer detector), with
older alerts already reviewed. Rebuild it with `make demo-data`.

### Docker (everything)

```bash
docker compose up --build                     # Kafka, MongoDB, scoring API, worker, detector, alerts API, dashboard
docker compose --profile demo up replay       # in another terminal: stream transactions and chargebacks
```

| Service | URL |
|---|---|
| Dashboard | http://localhost:8080 |
| Scoring API docs | http://localhost:8000/docs |
| Alerts API | http://localhost:3000/alerts, http://localhost:3000/stats, http://localhost:3000/compromises |
| Live feed (WebSocket) | ws://localhost:3000/alerts/live |
| Kafka | localhost:9092 |
| MongoDB | localhost:27017 (database `fraud`) |

### Locally (no Docker)

Needs Python 3.10+ and Node 20+.

```bash
cd fraud_engine
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python -m fraud_engine.train                  # ~1 min: simulate, train, write models/ and reports/
python -m fraud_engine.compromise             # replay through the skimmer detector
pytest                                        # 50 tests (the Kafka + MongoDB one runs in CI)
uvicorn fraud_engine.api:app --port 8000      # scoring API

cd ../alerts-api && npm install && npm test   # 16 tests (3 need MongoDB and run in CI)
cd ../dashboard && npm install && npm test    # 5 tests
```

`make help` lists shortcuts for all of these.

Try the scoring API:

```bash
curl -X POST localhost:8000/v1/score -H 'Content-Type: application/json' -d '{
  "transaction_id": "t1", "timestamp": 1767268800, "card_id": "c00001", "merchant_id": "m00042",
  "merchant_category": "electronics", "amount": 1299.99, "channel": "online",
  "latitude": 25.76, "longitude": -80.19}'
```

## APIs

**Scoring service** (FastAPI, `fraud_engine/fraud_engine/api.py`)

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/health` | Status, model version, cards tracked |
| `GET` | `/v1/model` | Model version, threshold, features, test metrics |
| `POST` | `/v1/score` | Score one transaction: probability, alert decision, reason codes |
| `POST` | `/v1/score/batch` | Score up to 1,000 transactions in order |

**Alerts API** (Node.js + Fastify, `alerts-api/`)

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/alerts?status=&cardId=&minProbability=&limit=&cursor=` | Newest first, keyset pagination |
| `GET` | `/alerts/:id` | One alert with reasons and review history |
| `PATCH` | `/alerts/:id` | Record a decision: `{status, analyst, note?, fraudCategory?}`. `fraudCategory` (`counterfeit`, `card_not_present`, `lost_stolen`) is required to confirm fraud, and the confirmation is published to `fraud.feedback` |
| `GET` | `/stats` | Counts by status, reviewed precision, top reasons, by category (MongoDB aggregation) |
| `GET` | `/compromises?limit=` | Suspected skimmers, newest first, with exposed cards |
| `WS` | `/alerts/live` | `{type: "alert"}` and `{type: "compromise"}` messages as they happen |

## Tests and CI

- **Python:** 50 tests, plus an end-to-end test against real Kafka and MongoDB. They cover simulator determinism (and
  that skimming victims really shopped at a skimmer), feature correctness and no leakage, training quality, reason codes
  and their wording, the API, the worker (dead letters, idempotent redelivery, analyst reviews kept), the skimmer
  detector (flags a skimmed pump but not the pharmacy everyone uses, ignores non-counterfeit reports), the S3 registry
  (mocked with moto), and **Kafka → worker + detector → MongoDB**.
- **TypeScript API:** 16 tests, plus 3 against a real MongoDB: pagination, filtering, validation (category required to
  confirm fraud), feedback publishing, stats, skimmers, the WebSocket feed and the shared contracts.
- **Dashboard:** typecheck, tests for queue merging, formatting and the reissue CSV, and a production build.
- **GitHub Actions:** lint and tests for every part, an integration job with **real Kafka and MongoDB service
  containers**, and Docker image builds.

## Project structure

```
.
├── fraud_engine/                 Python: simulator, features, model, scoring API, stream processing
│   ├── fraud_engine/
│   │   ├── simulator.py          synthetic transactions, fraud patterns, skimmers, chargebacks
│   │   ├── features.py           per-card streaming features (training = serving)
│   │   ├── dataset.py            feature table + time split
│   │   ├── model.py              FraudNet (PyTorch)
│   │   ├── train.py              training, threshold, baselines, bundle export
│   │   ├── evaluate.py           metrics, rules engine, logistic regression
│   │   ├── scoring.py            online scorer + reason codes
│   │   ├── compromise.py         skimmer detection (common point of purchase) + evaluation
│   │   ├── demo_data.py          dashboard demo data from the real pipeline
│   │   ├── api.py                FastAPI service
│   │   ├── registry.py           model bundles, local and S3
│   │   └── stream/               Kafka source/sink, worker, detector service, MongoDB stores, replay tool
│   ├── models/fraudnet/          trained model bundle
│   ├── reports/                  metrics.json (model), compromise.json (skimmer detection)
│   └── tests/
├── alerts-api/                   Node.js + TypeScript analyst API (Fastify, MongoDB, kafkajs, WebSocket)
├── dashboard/                    React + TypeScript fraud desk (Vite, served by nginx in Docker)
├── contracts/                    shared alert, feedback and compromise documents both languages test against
├── docs/                         screenshots
├── docker-compose.yml
└── .github/workflows/ci.yml
```

## Roadmap

- [x] Transaction simulator with labelled fraud patterns, skimmers and chargebacks
- [x] Streaming feature engine shared by training and serving
- [x] PyTorch model with baselines, time-based evaluation and reason codes
- [x] FastAPI scoring service
- [x] Kafka stream worker with dead-letter topic and idempotent MongoDB alerts
- [x] Node.js + TypeScript alerts API with live WebSocket feed
- [x] S3 model registry, Docker Compose, CI with real Kafka and MongoDB
- [x] **Skimmer detection** from confirmed fraud (common point of purchase), with reissue lists
- [x] **React analyst dashboard**: live queue, case files, decisions, suspected skimmers, model performance
- [x] **Analyst feedback loop**: categorized decisions flow back through Kafka
- [ ] **Retraining from analyst feedback**: confirmed and cleared alerts become new training labels
- [ ] **Drift monitoring**: feature and score distributions (PSI) with alerts when the model goes stale
- [ ] **Load testing with Apache JMeter** for both APIs
- [ ] **AWS deployment**: Terraform for MSK (Kafka), ECS Fargate, DocumentDB, and the S3 registry
- [ ] **Redis online feature store** so the REST scoring API can scale beyond one instance

## License

MIT. See `LICENSE`.
