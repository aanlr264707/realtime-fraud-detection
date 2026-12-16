import math

import pytest

from fraud_engine.config import NUMERIC_FEATURES
from fraud_engine.features import FeatureStore

T0 = 1_767_225_600.0  # 2026-01-01 00:00 UTC


def txn(minutes, amount=40.0, merchant="m1", category="grocery", lat=40.71, lon=-74.01, card="c1", channel="in_store"):
    return {"transaction_id": f"t{minutes}", "timestamp": T0 + minutes * 60, "card_id": card,
            "merchant_id": merchant, "merchant_category": category, "amount": amount,
            "channel": channel, "latitude": lat, "longitude": lon}


def test_first_transaction_has_no_history():
    f = FeatureStore().process(txn(0))
    assert f["txn_count_24h"] == 0 and f["amount_zscore"] == 0
    assert f["is_new_merchant"] == 1 and f["log_card_history"] == 0
    assert set(NUMERIC_FEATURES) <= set(f)


def test_features_never_include_the_current_transaction():
    store = FeatureStore()
    store.process(txn(0))
    f = store.process(txn(1, amount=5000))
    assert f["txn_count_1h"] == 1            # only the earlier one
    assert f["log_amount_sum_24h"] == pytest.approx(math.log1p(40))


def test_windows_expire():
    store = FeatureStore()
    store.process(txn(0))
    store.process(txn(30))
    later = store.process(txn(90))           # 0 is 90 min ago, 30 is 60 min ago
    assert later["txn_count_1h"] == 1 and later["txn_count_24h"] == 2
    next_day = store.process(txn(60 * 26))
    assert next_day["txn_count_24h"] == 0


def test_card_testing_probes_are_counted():
    store = FeatureStore()
    for i in range(3):
        store.process(txn(i, amount=1.5, merchant=f"m{i}", channel="online"))
    assert store.process(txn(5, amount=900, channel="online"))["small_txn_count_1h"] == 3


def test_amount_zscore_flags_unusual_spend():
    store = FeatureStore()
    for i in range(10):
        store.process(txn(i * 600, amount=40 + i))
    assert store.process(txn(7000, amount=45))["amount_zscore"] < 2
    assert store.process(txn(7001, amount=2000))["amount_zscore"] > 5


def test_impossible_travel_and_distance_from_home():
    store = FeatureStore()
    for i in range(5):
        store.process(txn(i * 60))                                   # New York
    f = store.process(txn(4 * 60 + 30, lat=34.05, lon=-118.24))     # LA, 30 minutes after the last NY charge
    assert math.expm1(f["log_distance_from_home_km"]) > 3500
    assert math.expm1(f["log_speed_from_last_kmh"]) > 5000


def test_home_location_ignores_trips():
    store = FeatureStore()
    for i in range(10):
        store.process(txn(i * 60))
    for i in range(5):
        store.process(txn(1000 + i * 60, lat=34.05, lon=-118.24))   # a trip to LA
    back_home = store.process(txn(3000))
    assert math.expm1(back_home["log_distance_from_home_km"]) < 50


def test_cards_are_independent():
    store = FeatureStore()
    store.process(txn(0, card="a"))
    assert store.process(txn(1, card="b"))["txn_count_1h"] == 0
    assert len(store) == 2
