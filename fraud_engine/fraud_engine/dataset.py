"""Turn simulated transactions into a feature table and split it by time.

The split is chronological (train on the past, test on the future), never
random: a random split would leak each card's future behaviour into training
and overstate how well the model works.

Usage::

    python -m fraud_engine.dataset --out data/features.parquet
"""

from __future__ import annotations

import argparse
from typing import Iterable, Tuple

import pandas as pd

from .config import CATEGORY_FEATURE, NUMERIC_FEATURES, SECONDS_PER_DAY
from .features import FeatureStore
from .simulator import SimulationConfig, Simulator, Transaction

ID_COLUMNS = ("transaction_id", "timestamp", "card_id", "amount", "is_fraud", "fraud_type")


def build_frame(transactions: Iterable[Transaction]) -> pd.DataFrame:
    """Replay transactions through a fresh ``FeatureStore``.

    Args:
        transactions: Transactions in time order.

    Returns:
        pandas.DataFrame: One row per transaction: ids, labels and every model feature.
    """
    store = FeatureStore()
    rows = []
    for txn in transactions:
        features = store.process(txn.to_event())
        rows.append({**{key: getattr(txn, key) for key in ID_COLUMNS}, **features})
    frame = pd.DataFrame(rows)
    return frame[list(ID_COLUMNS) + list(NUMERIC_FEATURES) + [CATEGORY_FEATURE]]


def time_split(frame: pd.DataFrame, start: float, train_days: int = 40,
               val_days: int = 10) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Split chronologically into train, validation and test.

    Args:
        frame: Output of ``build_frame``.
        start: Timestamp of day 0.
        train_days: Days used for training.
        val_days: Days after that used for early stopping and the alert threshold.

    Preconditions:
        ``train_days`` and ``val_days`` are positive.

    Returns:
        tuple: ``(train, validation, test)``; test is everything after validation.
    """
    assert train_days > 0 and val_days > 0, "time_split: day counts must be positive"
    day = (frame["timestamp"] - start) // SECONDS_PER_DAY
    train = frame[day < train_days]
    val = frame[(day >= train_days) & (day < train_days + val_days)]
    test = frame[day >= train_days + val_days]
    return train.reset_index(drop=True), val.reset_index(drop=True), test.reset_index(drop=True)


def main() -> None:
    """Command line: simulate and write the feature table to Parquet."""
    parser = argparse.ArgumentParser(description="Build the feature table from simulated transactions.")
    parser.add_argument("--out", default="data/features.parquet")
    parser.add_argument("--seed", type=int, default=SimulationConfig.seed)
    args = parser.parse_args()
    frame = build_frame(Simulator(SimulationConfig(seed=args.seed)).transactions())
    frame.to_parquet(args.out, index=False)
    print(f"Wrote {len(frame)} rows ({frame['is_fraud'].mean():.3%} fraud) to {args.out}")


if __name__ == "__main__":
    main()
