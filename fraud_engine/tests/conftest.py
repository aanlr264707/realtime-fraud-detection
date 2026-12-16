"""Shared fixtures: a small simulated dataset and a quickly trained model bundle."""

from dataclasses import replace

import pytest

from fraud_engine.dataset import build_frame, time_split
from fraud_engine.simulator import SimulationConfig, Simulator

# Small but fraud-heavy, so training is fast and every split has fraud.
SMALL = replace(SimulationConfig(), n_cards=700, n_extra_merchants=300, fraud_card_rate=0.25, seed=11)


@pytest.fixture(scope="session")
def simulator():
    return Simulator(SMALL)


@pytest.fixture(scope="session")
def transactions(simulator):
    return simulator.transactions()


@pytest.fixture(scope="session")
def splits(simulator, transactions):
    return time_split(build_frame(transactions), simulator.t0)


@pytest.fixture(scope="session")
def bundle_dir(splits, tmp_path_factory):
    import torch

    from fraud_engine.config import NUMERIC_FEATURES
    from fraud_engine.evaluate import best_f1_threshold
    from fraud_engine.model import CATEGORY_VOCAB
    from fraud_engine.registry import save_bundle
    from fraud_engine.train import TrainConfig, predict, train_model

    train, val, _ = splits
    model, _ = train_model(train, val, TrainConfig(epochs=4, patience=2))
    threshold = best_f1_threshold(val["is_fraud"].to_numpy().astype(int), predict(model, val))
    metadata = {
        "version": "fraudnet-test", "threshold": threshold,
        "numeric_features": list(NUMERIC_FEATURES), "category_feature": "merchant_category",
        "category_vocab": CATEGORY_VOCAB, "feature_mean": [float(v) for v in model.mean],
    }
    path = tmp_path_factory.mktemp("bundle")
    save_bundle(model, metadata, str(path))
    torch.manual_seed(0)
    return str(path)
