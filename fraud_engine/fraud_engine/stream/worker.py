"""The streaming worker: consume transactions, score them, raise alerts.

For every transaction on ``transactions``:

1. validate it; malformed messages go to ``transactions.dlq`` with the error
2. update the card's features and score it
3. publish the score to ``transactions.scored``
4. if it is an alert: save it to MongoDB and publish it to ``fraud.alerts``
   (the Node.js API pushes these to analysts over WebSocket)

Offsets are committed only after a batch's outputs are flushed (at-least-once),
and alert writes are idempotent, so a crash and restart can't lose or
duplicate alerts.

Run it::

    python -m fraud_engine.stream.worker --bootstrap localhost:9092 --mongo mongodb://localhost:27017
"""

from __future__ import annotations

import argparse
import logging
import signal
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from pydantic import ValidationError

from ..api import TransactionIn
from ..scoring import Scorer
from . import ALERTS_TOPIC, DEAD_LETTER_TOPIC, SCORED_TOPIC, TRANSACTIONS_TOPIC
from .alerts import AlertStore, MongoAlertStore, build_alert
from .messaging import KafkaSink, KafkaSource, Sink, Source, ensure_topics

log = logging.getLogger("fraud_engine.worker")


@dataclass
class Topics:
    transactions: str = TRANSACTIONS_TOPIC
    scored: str = SCORED_TOPIC
    alerts: str = ALERTS_TOPIC
    dead_letter: str = DEAD_LETTER_TOPIC


@dataclass
class WorkerStats:
    processed: int = 0
    alerts: int = 0
    rejected: int = 0
    started: float = field(default_factory=time.time)

    @property
    def per_second(self) -> float:
        elapsed = time.time() - self.started
        return self.processed / elapsed if elapsed > 0 else 0.0


class StreamWorker:
    """Ties a source, a scorer, a sink and an alert store together.

    Args:
        source: Incoming transactions.
        sink: Outgoing scores, alerts and rejects.
        scorer: Model plus feature state.
        alerts: Alert storage.
        topics: Output topic names.
        batch_size: Messages per poll / commit.
    """

    def __init__(self, source: Source, sink: Sink, scorer: Scorer, alerts: AlertStore,
                 topics: Optional[Topics] = None, batch_size: int = 500):
        assert batch_size >= 1, "StreamWorker: batch_size must be at least 1"
        self.source, self.sink, self.scorer, self.alerts = source, sink, scorer, alerts
        self.topics, self.batch_size = topics or Topics(), batch_size
        self.stats = WorkerStats()

    def handle(self, event: Any) -> None:
        """Process one decoded message."""
        try:
            if not isinstance(event, dict):
                raise ValueError("message is not a JSON object")
            txn = TransactionIn.model_validate(event).model_dump()
        except (ValidationError, ValueError) as error:
            self.stats.rejected += 1
            key = event.get("card_id", "unknown") if isinstance(event, dict) else "unknown"
            self.sink.publish(self.topics.dead_letter, str(key), {"event": event, "error": str(error)[:500]})
            return
        result = self.scorer.score(txn)
        self.sink.publish(self.topics.scored, txn["card_id"], {**txn, **result.to_dict()})
        if result.is_alert:
            alert = build_alert(txn, result)
            self.alerts.save(alert)
            self.sink.publish(self.topics.alerts, txn["card_id"], alert)
            self.stats.alerts += 1
        self.stats.processed += 1

    def run(self, max_messages: Optional[int] = None, idle_timeout: Optional[float] = None,
            stop: Optional[threading.Event] = None) -> WorkerStats:
        """Process messages until told to stop.

        Args:
            max_messages: Stop after this many messages (None = forever).
            idle_timeout: Stop after this many seconds with no messages (None = never).
            stop: Event that ends the loop when set (signal handlers set it).

        Returns:
            WorkerStats: Counts for this run.
        """
        idle_since = time.time()
        handled = 0
        while not (stop and stop.is_set()):
            want = self.batch_size if max_messages is None else min(self.batch_size, max_messages - handled)
            if want <= 0:
                break
            events = self.source.poll(want, timeout=1.0)
            if not events:
                if idle_timeout is not None and time.time() - idle_since >= idle_timeout:
                    break
                continue
            idle_since = time.time()
            for event in events:
                self.handle(event)
            handled += len(events)
            self.sink.flush()
            self.source.commit()
            log.info("processed=%d alerts=%d rejected=%d (%.0f/s)", self.stats.processed,
                     self.stats.alerts, self.stats.rejected, self.stats.per_second)
        return self.stats


def main() -> None:
    """Command line entry point."""
    parser = argparse.ArgumentParser(description="Score the transaction stream.")
    parser.add_argument("--bootstrap", default="localhost:9092")
    parser.add_argument("--mongo", default="mongodb://localhost:27017")
    parser.add_argument("--model-dir", default="models/fraudnet")
    parser.add_argument("--group", default="fraud-scorer")
    parser.add_argument("--max-messages", type=int, default=None)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    topics = Topics()
    ensure_topics(args.bootstrap, [topics.transactions, topics.scored, topics.alerts, topics.dead_letter])
    worker = StreamWorker(KafkaSource(args.bootstrap, topics.transactions, args.group),
                          KafkaSink(args.bootstrap), Scorer.from_directory(args.model_dir),
                          MongoAlertStore.connect(args.mongo), topics)
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    try:
        stats = worker.run(max_messages=args.max_messages, stop=stop)
    finally:
        worker.source.close()
    log.info("stopped: processed=%d alerts=%d rejected=%d", stats.processed, stats.alerts, stats.rejected)


if __name__ == "__main__":
    main()
