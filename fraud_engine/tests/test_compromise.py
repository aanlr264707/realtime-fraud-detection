import math
from dataclasses import replace

import pytest

from fraud_engine.compromise import CompromiseDetector, DetectorConfig, binomial_tail, evaluate
from fraud_engine.simulator import Simulator
from fraud_engine.stream import COMPROMISED_TOPIC
from fraud_engine.stream.compromises import InMemoryCompromiseStore
from fraud_engine.stream.detector import DetectorService
from fraud_engine.stream.messaging import InMemorySink, InMemorySource
from tests.conftest import SMALL

DAY = 86_400.0
T0 = 1_767_225_600.0
TOWN = (40.0, -75.0)


def visit(card, merchant, day, lat=TOWN[0], lon=TOWN[1]):
    return {"transaction_id": f"{card}-{merchant}-{day}", "timestamp": T0 + day * DAY, "card_id": card,
            "merchant_id": merchant, "merchant_category": "gas", "amount": 40.0, "channel": "in_store",
            "latitude": lat, "longitude": lon}


def report(card, category="counterfeit", fraud_day=18, reported_day=20):
    return {"type": "fraud_confirmed", "card_id": card, "transaction_id": f"f-{card}",
            "fraud_category": category, "fraud_at": T0 + fraud_day * DAY,
            "reported_at": T0 + reported_day * DAY, "source": "chargeback", "analyst": None}


def town_events():
    """60 locals use the pharmacy; 12 of them buy gas at the skimmed pump in days 10-14."""
    cards = [f"c{i:02d}" for i in range(60)]
    events = []
    for day in range(0, 20):
        for i, card in enumerate(cards):
            if (i + day) % 3 == 0:
                events.append(visit(card, "pharmacy", day + 0.3))
            if i < 12 and 10 <= day <= 14 and (i + day) % 5 == 0:
                events.append(visit(card, "skimmed-gas", day + 0.5))
            if i >= 20 and (i + day) % 7 == 0:
                events.append(visit(card, f"grocery-{i % 4}", day + 0.6))
    return sorted(events, key=lambda e: e["timestamp"]), cards


def test_binomial_tail():
    assert binomial_tail(0, 10, 0.3) == 1.0
    assert binomial_tail(11, 10, 0.3) == 0.0
    assert binomial_tail(10, 10, 0.5) == pytest.approx(0.5 ** 10)
    assert binomial_tail(1, 5, 0.2) == pytest.approx(1 - 0.8 ** 5)
    with pytest.raises(AssertionError):
        binomial_tail(1, 5, 1.5)


def test_flags_the_skimmer_not_the_pharmacy_everyone_uses():
    events, cards = town_events()
    detector = CompromiseDetector()
    for event in events:
        detector.observe(event)
    found = []
    for card in cards[:8]:                       # 8 victims, all of whom bought gas at the pump
        found += detector.report(report(card))
    flagged = {c.merchant_id for c in found}
    assert flagged == {"skimmed-gas"}
    compromise = found[0]
    assert compromise.p_value < DetectorConfig.alpha
    assert set(cards[:8]) <= set(compromise.exposed_cards)       # victims are on the reissue list
    assert set(compromise.exposed_cards) <= set(cards[:12])      # only pump customers are reissued
    assert detector.report(report(cards[8])) == []               # each merchant is flagged once


def test_only_counterfeit_reports_count():
    events, cards = town_events()
    detector = CompromiseDetector()
    for event in events:
        detector.observe(event)
    for card in cards[:8]:
        assert detector.report(report(card, category="card_not_present")) == []
    assert not detector.flagged


def test_reports_only_use_visits_before_the_fraud():
    events, cards = town_events()
    detector = CompromiseDetector()
    for event in events:
        detector.observe(event)
    for card in cards[:8]:   # "fraud" started on day 5: the pump visits (days 10-14) came after it
        assert detector.report(report(card, fraud_day=5, reported_day=20)) == []


def test_history_must_cover_the_test_windows():
    with pytest.raises(AssertionError):
        CompromiseDetector(DetectorConfig(retention_days=20))


def test_detector_service_publishes_and_stores_compromises():
    events, cards = town_events()
    stream = events + [report(card) for card in cards[:8]] + ["junk", {"type": "other"}]
    sink, store = InMemorySink(), InMemoryCompromiseStore()
    stats = DetectorService(InMemorySource(stream), sink, store).run(idle_timeout=0)
    assert stats.reports == 8 and stats.compromises == 1 and stats.ignored == 2
    assert list(store.documents) == ["skimmed-gas"]
    published = sink.topics[COMPROMISED_TOPIC][0]
    assert published["key"] == "skimmed-gas" and published["value"]["exposed_count"] >= 8


def test_compromise_documents_match_the_shared_contract():
    import json
    from pathlib import Path
    contract = json.loads((Path(__file__).parents[2] / "contracts" / "compromise.example.json").read_text())
    events, cards = town_events()
    detector = CompromiseDetector()
    for event in events:
        detector.observe(event)
    document = [c for card in cards[:8] for c in detector.report(report(card))][0].to_document()
    assert set(document) == set(contract)


def test_evaluate_reports_operating_point_metrics():
    simulator = Simulator(replace(SMALL, n_cards=400))
    result = evaluate(simulator, simulator.transactions(), DetectorConfig())
    assert result["skimmers"] == len(simulator.skimmers)
    assert 0 <= result["skimmers_found"] <= result["skimmers"]
    assert 0.0 <= result["share_of_skimming_dollars_prevented"] <= 1.0
    assert not math.isnan(result["skimming_dollars"])


def test_feedback_events_match_the_shared_contract(simulator, transactions):
    """contracts/feedback.example.json is what the alerts API publishes when an analyst confirms fraud."""
    import json
    from pathlib import Path
    contract = json.loads((Path(__file__).parents[2] / "contracts" / "feedback.example.json").read_text())
    event = simulator.fraud_reports(transactions)[0].to_event()
    assert set(event) == set(contract)
    assert contract["fraud_category"] in {"counterfeit", "card_not_present", "lost_stolen"}
