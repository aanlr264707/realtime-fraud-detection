"""The compromise-detector service: finds skimmers in the live stream.

It reads two topics with its own consumer group, so it sees *every* transaction
(merchant traffic must be global for the share test) plus every confirmed fraud
report:

* ``transactions``    -> merchant and card visit history
* ``fraud.feedback``  -> counterfeit confirmations from analysts and chargebacks

When a merchant is flagged, the detector writes it (with the cards to reissue)
to MongoDB ``compromises`` and publishes it to ``merchant.compromised``; the
alerts API pushes it to the analyst dashboard live.

Run it::

    python -m fraud_engine.stream.detector --bootstrap localhost:9092 --mongo mongodb://localhost:27017
"""

from __future__ import annotations

import argparse
import logging
import signal
import threading
import time
from dataclasses import dataclass
from typing import Any, Optional

from pydantic import ValidationError

from ..api import TransactionIn
from ..compromise import CompromiseDetector, DetectorConfig
from . import COMPROMISED_TOPIC, FEEDBACK_TOPIC, TRANSACTIONS_TOPIC
from .compromises import CompromiseStore, MongoCompromiseStore
from .messaging import KafkaSink, KafkaSource, Sink, Source, ensure_topics

log = logging.getLogger("fraud_engine.detector")


@dataclass
class DetectorStats:
    transactions: int = 0
    reports: int = 0
    compromises: int = 0
    ignored: int = 0


class DetectorService:
    """Feeds a ``CompromiseDetector`` from a mixed stream and publishes what it finds.

    Args:
        source: Transactions and ``fraud_confirmed`` events, in any interleaving.
        sink: Where ``merchant.compromised`` events go.
        store: Where compromise documents are saved.
        detector: The detector (a default one if omitted).
        topic: Output topic name.
    """

    def __init__(self, source: Source, sink: Sink, store: CompromiseStore,
                 detector: Optional[CompromiseDetector] = None, topic: str = COMPROMISED_TOPIC):
        self.source, self.sink, self.store = source, sink, store
        self.detector = detector or CompromiseDetector()
        self.topic = topic
        self.stats = DetectorStats()

    def handle(self, event: Any) -> None:
        """Route one decoded message."""
        if isinstance(event, dict) and event.get("type") == "fraud_confirmed":
            self.stats.reports += 1
            for compromise in self.detector.report(event):
                document = compromise.to_document()
                self.store.save(document)
                self.sink.publish(self.topic, compromise.merchant_id, document)
                self.stats.compromises += 1
                log.warning("suspected skimmer at %s: %d victims, %d cards to reissue (p=%.1e)",
                            compromise.merchant_id, len(compromise.victims), len(compromise.exposed_cards),
                            compromise.p_value)
            return
        try:
            txn = TransactionIn.model_validate(event).model_dump()
        except (ValidationError, TypeError, ValueError):
            self.stats.ignored += 1  # the scoring worker sends bad messages to the DLQ
            return
        self.detector.observe(txn)
        self.stats.transactions += 1

    def run(self, max_messages: Optional[int] = None, idle_timeout: Optional[float] = None,
            stop: Optional[threading.Event] = None, batch_size: int = 1000) -> DetectorStats:
        """Process messages until told to stop (same contract as ``StreamWorker.run``)."""
        idle_since, handled = time.time(), 0
        while not (stop and stop.is_set()):
            want = batch_size if max_messages is None else min(batch_size, max_messages - handled)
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
        return self.stats


def main() -> None:
    """Command line entry point."""
    parser = argparse.ArgumentParser(description="Find compromised merchants (skimmers) in the stream.")
    parser.add_argument("--bootstrap", default="localhost:9092")
    parser.add_argument("--mongo", default="mongodb://localhost:27017")
    parser.add_argument("--alpha", type=float, default=DetectorConfig.alpha)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ensure_topics(args.bootstrap, [TRANSACTIONS_TOPIC, FEEDBACK_TOPIC, COMPROMISED_TOPIC])
    service = DetectorService(KafkaSource(args.bootstrap, [TRANSACTIONS_TOPIC, FEEDBACK_TOPIC], "compromise-detector"),
                              KafkaSink(args.bootstrap), MongoCompromiseStore.connect(args.mongo),
                              CompromiseDetector(DetectorConfig(alpha=args.alpha)))
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    try:
        stats = service.run(stop=stop)
    finally:
        service.source.close()
    log.info("stopped: %s", stats)


if __name__ == "__main__":
    main()
