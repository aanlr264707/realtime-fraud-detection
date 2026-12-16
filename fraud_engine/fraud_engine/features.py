"""Streaming features, computed one transaction at a time.

The same ``FeatureStore`` builds the training set (replaying history in time
order) and serves live traffic, so training and serving can't drift apart
("training/serving skew"). Each feature uses only the card's *past*
transactions: features are computed first, then the card's state is updated.

State is per card, which is what makes the stream worker scalable: Kafka
partitions transactions by ``card_id``, so every card's events land on one
partition and one worker owns that card's state.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, Mapping, Optional, Set, Tuple

from .config import SMALL_AMOUNT
from .simulator import haversine_km

HOUR = 3600.0
DAY = 86_400.0
MAX_GAP = 30 * DAY
HOME_ALPHA = 0.05          # how quickly the "usual location" follows the card
HOME_JUMP_KM = 500.0       # ignore far-away transactions when learning the usual location
MIN_HISTORY_FOR_ZSCORE = 3


@dataclass
class CardState:
    """Everything remembered about one card."""

    count: int = 0
    mean_log_amount: float = 0.0
    m2_log_amount: float = 0.0           # Welford's running variance
    last_ts: Optional[float] = None
    last_lat: float = 0.0
    last_lon: float = 0.0
    home_lat: Optional[float] = None
    home_lon: Optional[float] = None
    home_count: int = 0
    window: Deque[Tuple[float, float]] = field(default_factory=deque)   # (timestamp, amount), last 24 h
    merchants: Set[str] = field(default_factory=set)
    categories: Set[str] = field(default_factory=set)

    @property
    def std_log_amount(self) -> float:
        return math.sqrt(self.m2_log_amount / (self.count - 1)) if self.count > 1 else 0.0


class FeatureStore:
    """Per-card state plus the feature computation."""

    def __init__(self) -> None:
        self.cards: Dict[str, CardState] = {}

    def __len__(self) -> int:
        return len(self.cards)

    def process(self, txn: Mapping[str, object]) -> Dict[str, object]:
        """Compute features for ``txn`` from the card's history, then remember ``txn``.

        Args:
            txn: Transaction event with ``timestamp``, ``card_id``, ``merchant_id``,
                ``merchant_category``, ``amount``, ``channel``, ``latitude`` and ``longitude``.

        Returns:
            dict: Feature name -> value (numeric features plus ``merchant_category``).
        """
        state = self.cards.setdefault(str(txn["card_id"]), CardState())
        features = compute_features(state, txn)
        update_state(state, txn)
        return features


def _evict(state: CardState, now: float) -> None:
    """Drop window entries older than 24 hours."""
    while state.window and now - state.window[0][0] > DAY:
        state.window.popleft()


def compute_features(state: CardState, txn: Mapping[str, object]) -> Dict[str, object]:
    """Features for ``txn`` given the card's state *before* this transaction.

    Args:
        state: The card's state (its 24-hour window is trimmed as a side effect).
        txn: The transaction event.

    Returns:
        dict: Feature name -> value.
    """
    ts = float(txn["timestamp"])
    amount = float(txn["amount"])
    lat, lon = float(txn["latitude"]), float(txn["longitude"])
    _evict(state, ts)

    log_amount = math.log1p(amount)
    if state.count >= MIN_HISTORY_FOR_ZSCORE:
        zscore = (log_amount - state.mean_log_amount) / max(state.std_log_amount, 0.25)
    else:
        zscore = 0.0

    count_1h = small_1h = 0
    sum_24h = 0.0
    for when, past_amount in state.window:
        sum_24h += past_amount
        if ts - when <= HOUR:
            count_1h += 1
            small_1h += past_amount < SMALL_AMOUNT

    gap = min(ts - state.last_ts, MAX_GAP) if state.last_ts is not None else MAX_GAP
    if state.home_lat is not None:
        from_home = haversine_km(state.home_lat, state.home_lon, lat, lon)
    else:
        from_home = 0.0
    if state.last_ts is not None:
        hours = max(gap / HOUR, 1 / 60)          # at least one minute apart
        speed = min(haversine_km(state.last_lat, state.last_lon, lat, lon) / hours, 20_000.0)
    else:
        speed = 0.0

    hour = (ts % DAY) / HOUR
    return {
        "log_amount": log_amount,
        "amount_zscore": max(-5.0, min(10.0, zscore)),
        "hour_sin": math.sin(2 * math.pi * hour / 24),
        "hour_cos": math.cos(2 * math.pi * hour / 24),
        "is_online": 1.0 if txn["channel"] == "online" else 0.0,
        "txn_count_1h": float(count_1h),
        "txn_count_24h": float(len(state.window)),
        "log_amount_sum_24h": math.log1p(sum_24h),
        "small_txn_count_1h": float(small_1h),
        "log_seconds_since_last": math.log1p(max(gap, 0.0)),
        "log_distance_from_home_km": math.log1p(from_home),
        "log_speed_from_last_kmh": math.log1p(speed),
        "is_new_merchant": 0.0 if txn["merchant_id"] in state.merchants else 1.0,
        "is_new_category": 0.0 if txn["merchant_category"] in state.categories else 1.0,
        "log_card_history": math.log1p(min(state.count, 1000)),
        "merchant_category": str(txn["merchant_category"]),
    }


def update_state(state: CardState, txn: Mapping[str, object]) -> None:
    """Fold ``txn`` into the card's state.

    Args:
        state: The card's state.
        txn: The transaction event.
    """
    ts = float(txn["timestamp"])
    amount = float(txn["amount"])
    lat, lon = float(txn["latitude"]), float(txn["longitude"])
    log_amount = math.log1p(amount)

    state.count += 1
    delta = log_amount - state.mean_log_amount
    state.mean_log_amount += delta / state.count
    state.m2_log_amount += delta * (log_amount - state.mean_log_amount)

    if state.home_lat is None:
        state.home_lat, state.home_lon, state.home_count = lat, lon, 1
    elif state.home_count < 3 or haversine_km(state.home_lat, state.home_lon, lat, lon) < HOME_JUMP_KM:
        alpha = max(HOME_ALPHA, 1 / (state.home_count + 1))
        state.home_lat += alpha * (lat - state.home_lat)
        state.home_lon += alpha * (lon - state.home_lon)
        state.home_count += 1

    state.last_ts, state.last_lat, state.last_lon = ts, lat, lon
    state.window.append((ts, amount))
    state.merchants.add(str(txn["merchant_id"]))
    state.categories.add(str(txn["merchant_category"]))
