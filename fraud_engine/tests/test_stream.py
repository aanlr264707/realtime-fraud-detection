import mongomock
import pytest

from fraud_engine.scoring import Scorer
from fraud_engine.stream import ALERTS_TOPIC, DEAD_LETTER_TOPIC, SCORED_TOPIC
from fraud_engine.stream.alerts import InMemoryAlertStore, MongoAlertStore
from fraud_engine.stream.messaging import InMemorySink, InMemorySource
from fraud_engine.stream.replay import replay
from fraud_engine.stream.worker import StreamWorker
from tests.conftest import SMALL


@pytest.fixture()
def events(transactions):
    return [t.to_event() for t in transactions[:4000]]


def test_worker_scores_everything_and_raises_alerts(bundle_dir, events):
    sink, store = InMemorySink(), InMemoryAlertStore()
    source = InMemorySource(events)
    worker = StreamWorker(source, sink, Scorer.from_directory(bundle_dir), store, batch_size=500)
    stats = worker.run(idle_timeout=0)
    assert stats.processed == len(events) and stats.rejected == 0
    assert len(sink.topics[SCORED_TOPIC]) == len(events)
    assert stats.alerts == len(sink.topics[ALERTS_TOPIC]) == len(store.alerts) > 0
    assert source.committed == len(events)
    alert = next(iter(store.alerts.values()))
    assert alert["status"] == "open" and alert["reasons"]
    # keyed by card so a card's events stay on one Kafka partition
    assert all(m["key"] == m["value"]["card_id"] for m in sink.topics[SCORED_TOPIC])


def test_bad_messages_go_to_the_dead_letter_topic(bundle_dir, events):
    bad = ["not json", {"transaction_id": "x"}, {**events[0], "amount": -5}, {**events[0], "channel": "fax"}]
    sink = InMemorySink()
    worker = StreamWorker(InMemorySource(bad + events[:50]), sink, Scorer.from_directory(bundle_dir),
                          InMemoryAlertStore())
    stats = worker.run(idle_timeout=0)
    assert stats.rejected == 4 and stats.processed == 50
    assert len(sink.topics[DEAD_LETTER_TOPIC]) == 4
    assert all("error" in m["value"] for m in sink.topics[DEAD_LETTER_TOPIC])


def test_max_messages_stops_early(bundle_dir, events):
    worker = StreamWorker(InMemorySource(events), InMemorySink(), Scorer.from_directory(bundle_dir),
                          InMemoryAlertStore(), batch_size=64)
    assert worker.run(max_messages=100).processed == 100


def test_mongo_alerts_are_idempotent_and_keep_analyst_reviews(bundle_dir, events):
    collection = mongomock.MongoClient()["fraud"]["alerts"]
    store = MongoAlertStore(collection)
    first = StreamWorker(InMemorySource(events), InMemorySink(), Scorer.from_directory(bundle_dir), store)
    alerts = first.run(idle_timeout=0).alerts
    assert collection.count_documents({}) == alerts > 0

    reviewed = collection.find_one()
    collection.update_one({"_id": reviewed["_id"]}, {"$set": {"status": "confirmed_fraud"}})

    # A redelivery of the same messages (e.g. after a crash before commit).
    replayed = StreamWorker(InMemorySource(events), InMemorySink(), Scorer.from_directory(bundle_dir), store)
    replayed.run(idle_timeout=0)
    assert collection.count_documents({}) == alerts
    assert collection.find_one({"_id": reviewed["_id"]})["status"] == "confirmed_fraud"


def test_replay_publishes_keyed_events():
    from dataclasses import replace
    sink = InMemorySink()
    sent = replay(sink, replace(SMALL, n_cards=20, days=3), topic="t", limit=25)
    assert sent == 25 and len(sink.topics["t"]) == 25
    assert all(m["key"] == m["value"]["card_id"] and "is_fraud" not in m["value"] for m in sink.topics["t"])


def test_alert_documents_match_the_shared_contract(bundle_dir, events):
    """contracts/alert.example.json is what the Node.js alerts API is tested against."""
    import json
    from pathlib import Path

    contract = json.loads((Path(__file__).parents[2] / "contracts" / "alert.example.json").read_text())
    store = InMemoryAlertStore()
    StreamWorker(InMemorySource(events), InMemorySink(), Scorer.from_directory(bundle_dir), store).run(idle_timeout=0)
    alert = next(iter(store.alerts.values()))
    assert set(alert) == set(contract)
    assert {type(alert[k]).__name__ for k in ("amount", "fraud_probability")} == {"float"}
    assert set(alert["reasons"][0]) == set(contract["reasons"][0])


def test_replay_can_include_chargebacks():
    from dataclasses import replace
    sink = InMemorySink()
    replay(sink, replace(SMALL, n_cards=150, days=30), topic="tx", feedback_topic="fb")
    assert sink.topics["fb"], "a fraud-heavy month should produce fraud reports"
    assert all(m["value"]["type"] == "fraud_confirmed" for m in sink.topics["fb"])
