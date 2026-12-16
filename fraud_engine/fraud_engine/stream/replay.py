"""Feed simulated transactions into Kafka, like a payment switch would.

Messages are keyed by ``card_id``, so every transaction for a card goes to the
same partition, in order. That is what lets each worker keep per-card state.

With ``--with-feedback`` it also publishes the simulated fraud reports
(chargebacks) to ``fraud.feedback`` at the moment they arrive, which is what the
compromise detector needs to find skimmers.

Usage::

    python -m fraud_engine.stream.replay --bootstrap localhost:9092 --cards 300 --days 14 --rate 200
"""

from __future__ import annotations

import argparse
import heapq
import time
from dataclasses import replace
from typing import Optional

from ..simulator import SimulationConfig, Simulator
from . import FEEDBACK_TOPIC, TRANSACTIONS_TOPIC
from .messaging import KafkaSink, Sink, ensure_topics


def replay(sink: Sink, config: SimulationConfig, topic: str = TRANSACTIONS_TOPIC,
           rate: float = 0.0, limit: Optional[int] = None,
           feedback_topic: Optional[str] = None) -> int:
    """Publish simulated transactions in time order (optionally with fraud reports).

    Args:
        sink: Where to publish.
        config: Simulation settings.
        topic: Destination topic for transactions.
        rate: Messages per second (0 = as fast as possible).
        limit: Stop after this many transactions.
        feedback_topic: If set, also publish fraud reports here when they arrive.

    Returns:
        int: Number of transactions published.
    """
    simulator = Simulator(config)
    transactions = simulator.transactions()
    pending = [(r.reported_at, i, r) for i, r in enumerate(simulator.fraud_reports(transactions))] \
        if feedback_topic else []
    heapq.heapify(pending)
    sent = 0
    for txn in transactions:
        if limit is not None and sent >= limit:
            break
        while pending and pending[0][0] <= txn.timestamp:
            report = heapq.heappop(pending)[2]
            sink.publish(feedback_topic, report.card_id, report.to_event())
        sink.publish(topic, txn.card_id, txn.to_event())
        sent += 1
        if rate > 0:
            time.sleep(1.0 / rate)
    sink.flush()
    return sent


def main() -> None:
    """Command line entry point."""
    parser = argparse.ArgumentParser(description="Publish simulated transactions to Kafka.")
    parser.add_argument("--bootstrap", default="localhost:9092")
    parser.add_argument("--cards", type=int, default=300)
    parser.add_argument("--days", type=int, default=14)
    parser.add_argument("--seed", type=int, default=99)
    parser.add_argument("--rate", type=float, default=0.0, help="messages per second (0 = no limit)")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--with-feedback", action="store_true", help="also publish simulated chargebacks")
    args = parser.parse_args()
    ensure_topics(args.bootstrap, [TRANSACTIONS_TOPIC, FEEDBACK_TOPIC])
    config = replace(SimulationConfig(), n_cards=args.cards, days=args.days, seed=args.seed)
    sent = replay(KafkaSink(args.bootstrap), config, rate=args.rate, limit=args.limit,
                  feedback_topic=FEEDBACK_TOPIC if args.with_feedback else None)
    print("Published", sent, "transactions to", TRANSACTIONS_TOPIC)


if __name__ == "__main__":
    main()
