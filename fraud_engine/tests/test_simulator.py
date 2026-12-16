from dataclasses import replace

from fraud_engine.simulator import ALL_FRAUD_TYPES, FRAUD_CATEGORY, SimulationConfig, Simulator, haversine_km
from tests.conftest import SMALL


def test_same_seed_same_data():
    config = replace(SMALL, n_cards=60)
    first = Simulator(config).transactions()
    second = Simulator(config).transactions()
    assert first == second
    assert first != Simulator(replace(config, seed=12)).transactions()


def test_stream_is_time_ordered_with_unique_ids(transactions):
    times = [t.timestamp for t in transactions]
    assert times == sorted(times)
    assert len({t.transaction_id for t in transactions}) == len(transactions)
    end = Simulator(SMALL).t0 + SMALL.days * 86_400
    assert all(t.timestamp < end for t in transactions)


def test_every_fraud_scenario_appears(transactions):
    seen = {t.fraud_type for t in transactions if t.is_fraud}
    assert seen == set(ALL_FRAUD_TYPES)
    assert all(t.fraud_type == "" for t in transactions if not t.is_fraud)


def test_card_testing_starts_with_tiny_charges(transactions):
    probes = [t for t in transactions if t.fraud_type == "card_testing" and t.amount < 5]
    assert probes and all(t.channel == "online" for t in probes)


def test_events_carry_no_labels(transactions):
    event = transactions[0].to_event()
    assert "is_fraud" not in event and "fraud_type" not in event
    assert set(event) >= {"transaction_id", "timestamp", "card_id", "amount", "latitude", "longitude"}


def test_default_fraud_rate_is_realistic():
    txns = Simulator(replace(SimulationConfig(), n_cards=800)).transactions()
    rate = sum(t.is_fraud for t in txns) / len(txns)
    assert 0.001 < rate < 0.01


def test_haversine():
    assert haversine_km(40.71, -74.01, 40.71, -74.01) == 0
    assert 3900 < haversine_km(40.71, -74.01, 34.05, -118.24) < 4000   # New York -> Los Angeles


def test_skimming_victims_shopped_at_a_skimmer_first(simulator, transactions):
    windows = {s.merchant_id: s for s in simulator.skimmers}
    first_fraud = {}
    for t in transactions:
        if t.fraud_type == "local_skimming":
            first_fraud.setdefault(t.card_id, t.timestamp)
    assert first_fraud
    for card, fraud_at in first_fraud.items():
        assert any(t.card_id == card and t.merchant_id in windows and not t.is_fraud
                   and windows[t.merchant_id].start <= t.timestamp <= windows[t.merchant_id].end < fraud_at + 8 * 86400
                   and t.timestamp < fraud_at for t in transactions)


def test_fraud_reports_arrive_after_the_fraud(simulator, transactions):
    reports = simulator.fraud_reports(transactions)
    by_id = {t.transaction_id: t for t in transactions}
    assert reports and [r.reported_at for r in reports] == sorted(r.reported_at for r in reports)
    for r in reports:
        txn = by_id[r.transaction_id]
        assert txn.is_fraud and r.fraud_at == txn.timestamp
        assert 86400 <= r.reported_at - r.fraud_at <= 4 * 86400 + 1
        assert r.fraud_category == FRAUD_CATEGORY[txn.fraud_type]
    assert set(reports[0].to_event()) == {"type", "card_id", "transaction_id", "fraud_category", "fraud_at",
                                          "reported_at", "source", "analyst"}
