import numpy as np
import torch

from fraud_engine.config import NUMERIC_FEATURES
from fraud_engine.evaluate import alert_metrics, best_f1_threshold, logistic_baseline, rules_baseline
from fraud_engine.model import FraudNet, category_ids
from fraud_engine.registry import load_bundle, save_bundle
from fraud_engine.train import predict


def test_trained_model_ranks_fraud_well(bundle_dir, splits):
    _, _, test = splits
    model, metadata = load_bundle(bundle_dir)
    metrics = alert_metrics(test, predict(model, test) >= metadata["threshold"], predict(model, test))
    assert metrics["pr_auc"] > 0.5 and metrics["roc_auc"] > 0.9
    assert 0 < metrics["alert_rate"] < 0.1


def test_bundle_round_trip_reproduces_the_model(splits, tmp_path):
    _, val, _ = splits
    torch.manual_seed(3)
    n = len(NUMERIC_FEATURES)
    model = FraudNet(torch.rand(n), torch.rand(n) + 0.5, hidden=(16, 8)).eval()
    save_bundle(model, {"version": "v", "threshold": 0.5}, str(tmp_path))
    loaded, metadata = load_bundle(str(tmp_path))
    assert metadata["architecture"]["hidden"] == [16, 8]
    assert np.allclose(predict(model, val.head(500)), predict(loaded, val.head(500)), atol=1e-6)


def test_unknown_categories_map_to_the_unknown_slot():
    assert category_ids(["grocery", "spaceships"]).tolist()[1] == 0


def test_threshold_and_metrics_helpers():
    labels = np.array([0, 0, 0, 1, 1])
    scores = np.array([0.1, 0.2, 0.7, 0.8, 0.9])
    assert best_f1_threshold(labels, scores) == 0.8
    frame_like = __import__("pandas").DataFrame({
        "is_fraud": labels.astype(bool), "amount": [10, 10, 10, 100, 300], "fraud_type": ["", "", "", "a", "b"]})
    m = alert_metrics(frame_like, scores >= 0.8, scores)
    assert (m["precision"], m["recall"], m["fraud_dollars_caught"]) == (1.0, 1.0, 1.0)
    assert m["recall_by_scenario"] == {"a": 1.0, "b": 1.0}


def test_neural_net_beats_the_rules_engine(bundle_dir, splits):
    train, val, test = splits
    model, metadata = load_bundle(bundle_dir)
    net = alert_metrics(test, predict(model, test) >= metadata["threshold"])
    rules = alert_metrics(test, rules_baseline(test))
    assert net["f1"] > rules["f1"]
    lr = logistic_baseline(train)
    assert lr.predict_proba(test[list(NUMERIC_FEATURES) + ["merchant_category"]])[:, 1].shape == (len(test),)
