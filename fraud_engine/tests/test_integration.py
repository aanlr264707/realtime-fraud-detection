"""End to end against real Kafka and MongoDB. CI runs this with service containers.

    KAFKA_BOOTSTRAP=localhost:9092 MONGO_URL=mongodb://localhost:27017 pytest -m integration
"""

import os
import uuid
from dataclasses import replace

import pytest

from fraud_engine.scoring import Scorer
from fraud_engine.stream.alerts import MongoAlertStore
from fraud_engine.stream.compromises import MongoCompromiseStore
from fraud_engine.stream.detector import DetectorService
from fraud_engine.stream.messaging import KafkaSink, KafkaSource, ensure_topics
from fraud_engine.stream.replay import replay
from fraud_engine.stream.worker import StreamWorker, Topics
from tests.conftest import SMALL

KAFKA = os.environ.get("KAFKA_BOOTSTRAP")
MONGO = os.environ.get("MONGO_URL")
pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not (KAFKA and MONGO), reason="set KAFKA_BOOTSTRAP and MONGO_URL")]


def test_kafka_to_mongo_pipeline(bundle_dir):
    from pymongo import MongoClient

    run = uuid.uuid4().hex[:8]
    topics = Topics(f"tx-{run}", f"scored-{run}", f"alerts-{run}", f"dlq-{run}")
    feedback, compromised = f"feedback-{run}", f"compromised-{run}"
    ensure_topics(KAFKA, [topics.transactions, topics.scored, topics.alerts, topics.dead_letter, feedback, compromised])
    sent = replay(KafkaSink(KAFKA), replace(SMALL, n_cards=150, days=20), topic=topics.transactions, limit=3000,
                  feedback_topic=feedback)

    client = MongoClient(MONGO)
    collection = client[f"fraud_it_{run}"]["alerts"]
    source = KafkaSource(KAFKA, topics.transactions, group_id=f"it-{run}")
    worker = StreamWorker(source, KafkaSink(KAFKA), Scorer.from_directory(bundle_dir),
                          MongoAlertStore(collection), topics)
    try:
        stats = worker.run(max_messages=sent, idle_timeout=60)
    finally:
        source.close()

    assert stats.processed == sent and stats.rejected == 0
    assert stats.alerts > 0
    assert collection.count_documents({}) == stats.alerts
    assert collection.count_documents({"status": "open"}) == stats.alerts

    # The compromise detector reads transactions *and* fraud reports from two topics.
    detector_source = KafkaSource(KAFKA, [topics.transactions, feedback], group_id=f"det-{run}")
    service = DetectorService(detector_source, KafkaSink(KAFKA),
                              MongoCompromiseStore(client[f"fraud_it_{run}"]["compromises"]), topic=compromised)
    try:
        detector_stats = service.run(idle_timeout=20)
    finally:
        detector_source.close()
    assert detector_stats.transactions == sent and detector_stats.reports > 0
    client.drop_database(f"fraud_it_{run}")
