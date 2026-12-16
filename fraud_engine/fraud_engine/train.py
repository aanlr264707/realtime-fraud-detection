"""Train FraudNet end to end and write a model bundle plus a metrics report.

Pipeline:

1. Simulate 60 days of transactions and replay them through the feature store.
2. Split by time: days 0-39 train, 40-49 validation, 50-59 test.
3. Train with a class-weighted loss (fraud is ~0.3% of rows), early-stopping on
   validation PR-AUC.
4. Pick the alert threshold on *validation* (best F1), then report on the
   untouched test period, next to a rules engine and a logistic regression.

Usage::

    python -m fraud_engine.train                       # writes models/fraudnet + reports/metrics.json
    python -m fraud_engine.train --epochs 5 --cards 1500   # quick run
"""

from __future__ import annotations

import argparse
import json
import math
import time
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd
import torch
from sklearn.metrics import average_precision_score
from torch import nn

from . import __version__
from .config import CATEGORY_FEATURE, NUMERIC_FEATURES
from .dataset import build_frame, time_split
from .evaluate import alert_metrics, best_f1_threshold, logistic_baseline, rules_baseline
from .model import CATEGORY_VOCAB, FraudNet, category_ids
from .registry import save_bundle
from .simulator import SimulationConfig, Simulator


@dataclass(frozen=True)
class TrainConfig:
    """Hyper-parameters.

    Attributes:
        epochs: Maximum passes over the training data.
        batch_size: Rows per gradient step.
        learning_rate: Adam learning rate.
        weight_decay: L2 penalty.
        patience: Epochs without validation improvement before stopping.
        hidden: Hidden layer widths.
        dropout: Dropout probability.
        seed: Torch / numpy seed.
    """

    epochs: int = 30
    batch_size: int = 512
    learning_rate: float = 2e-3
    weight_decay: float = 1e-5
    patience: int = 5
    hidden: Tuple[int, ...] = (64, 32)
    dropout: float = 0.1
    seed: int = 0


def to_tensors(frame: pd.DataFrame) -> Tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
    """Convert a feature table to model inputs.

    Args:
        frame: Rows with every numeric feature, the category and ``is_fraud``.

    Returns:
        tuple: ``(numeric [n, f] float, category [n] long, labels [n] float)``.
    """
    numeric = torch.tensor(frame[list(NUMERIC_FEATURES)].to_numpy(dtype=np.float32))
    return numeric, category_ids(frame[CATEGORY_FEATURE].tolist()), torch.tensor(
        frame["is_fraud"].to_numpy(dtype=np.float32))


@torch.no_grad()
def predict(model: nn.Module, frame: pd.DataFrame, batch_size: int = 8192) -> np.ndarray:
    """Fraud probabilities for every row.

    Args:
        model: Trained network.
        frame: Feature table.
        batch_size: Rows per forward pass.

    Returns:
        numpy.ndarray: Probabilities in [0, 1].
    """
    model.eval()
    numeric, category, _ = to_tensors(frame)
    out = [torch.sigmoid(model(numeric[i:i + batch_size], category[i:i + batch_size]))
           for i in range(0, len(frame), batch_size)]
    return torch.cat(out).numpy()


def train_model(train: pd.DataFrame, val: pd.DataFrame, config: TrainConfig) -> Tuple[FraudNet, List[Dict]]:
    """Fit FraudNet with early stopping on validation PR-AUC.

    Args:
        train: Training rows.
        val: Validation rows.
        config: Hyper-parameters.

    Preconditions:
        Both sets contain fraud examples.

    Returns:
        tuple: ``(best model, per-epoch history)``.
    """
    assert train["is_fraud"].any() and val["is_fraud"].any(), "train_model: need fraud in train and val"
    torch.manual_seed(config.seed)
    np.random.seed(config.seed)
    numeric, category, labels = to_tensors(train)
    model = FraudNet(numeric.mean(0), numeric.std(0), hidden=config.hidden, dropout=config.dropout)

    positives = float(labels.sum())
    # sqrt of the class ratio: enough weight to learn the rare class without
    # pushing every score toward 1.
    pos_weight = torch.tensor(math.sqrt((len(labels) - positives) / positives))
    loss_fn = nn.BCEWithLogitsLoss(pos_weight=pos_weight)
    optimizer = torch.optim.Adam(model.parameters(), lr=config.learning_rate, weight_decay=config.weight_decay)
    val_labels = val["is_fraud"].to_numpy().astype(int)

    best_state, best_ap, stale, history = None, -1.0, 0, []
    for epoch in range(1, config.epochs + 1):
        model.train()
        order = torch.randperm(len(labels))
        total = 0.0
        for start in range(0, len(order), config.batch_size):
            idx = order[start:start + config.batch_size]
            optimizer.zero_grad()
            loss = loss_fn(model(numeric[idx], category[idx]), labels[idx])
            loss.backward()
            optimizer.step()
            total += loss.item() * len(idx)
        val_ap = float(average_precision_score(val_labels, predict(model, val)))
        history.append({"epoch": epoch, "train_loss": round(total / len(labels), 5), "val_pr_auc": round(val_ap, 4)})
        print(f"epoch {epoch:2d}  loss {total / len(labels):.4f}  val PR-AUC {val_ap:.4f}")
        if val_ap > best_ap + 1e-4:
            best_ap, stale = val_ap, 0
            best_state = {k: v.clone() for k, v in model.state_dict().items()}
        else:
            stale += 1
            if stale >= config.patience:
                break
    model.load_state_dict(best_state)
    return model.eval(), history


def run(sim_config: SimulationConfig, train_config: TrainConfig, out_dir: str, report_path: str) -> Dict:
    """The whole pipeline: simulate, featurise, split, train, evaluate, export.

    Args:
        sim_config: Simulation settings.
        train_config: Hyper-parameters.
        out_dir: Where to write the model bundle.
        report_path: Where to write the metrics JSON.

    Returns:
        dict: The metrics report.
    """
    started = time.time()
    simulator = Simulator(sim_config)
    frame = build_frame(simulator.transactions())
    train, val, test = time_split(frame, simulator.t0)
    print(f"{len(frame)} transactions: train {len(train)}, val {len(val)}, test {len(test)}; "
          f"fraud rate {frame['is_fraud'].mean():.3%}")

    model, history = train_model(train, val, train_config)
    threshold = best_f1_threshold(val["is_fraud"].to_numpy().astype(int), predict(model, val))
    test_scores = predict(model, test)

    logistic = logistic_baseline(train)
    columns = list(NUMERIC_FEATURES) + [CATEGORY_FEATURE]
    lr_val = logistic.predict_proba(val[columns])[:, 1]
    lr_threshold = best_f1_threshold(val["is_fraud"].to_numpy().astype(int), lr_val)
    lr_test = logistic.predict_proba(test[columns])[:, 1]

    results = {
        "fraudnet": alert_metrics(test, test_scores >= threshold, test_scores),
        "logistic_regression": alert_metrics(test, lr_test >= lr_threshold, lr_test),
        "rules_engine": alert_metrics(test, rules_baseline(test)),
    }
    version = "fraudnet-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    metadata = {
        "version": version,
        "engine_version": __version__,
        "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "threshold": round(threshold, 6),
        "numeric_features": list(NUMERIC_FEATURES),
        "category_feature": CATEGORY_FEATURE,
        "category_vocab": CATEGORY_VOCAB,
        "feature_mean": [round(float(v), 6) for v in model.mean],
        "test_metrics": results["fraudnet"],
        "train_config": asdict(train_config),
        "simulation": {"n_cards": sim_config.n_cards, "days": sim_config.days, "seed": sim_config.seed},
    }
    save_bundle(model, metadata, out_dir)
    report = {
        "model_version": version,
        "data": {"transactions": len(frame), "fraud_rate": round(float(frame["is_fraud"].mean()), 5),
                 "train": len(train), "validation": len(val), "test": len(test)},
        "threshold": round(threshold, 6),
        "history": history,
        "test": results,
        "seconds": round(time.time() - started, 1),
    }
    Path(report_path).parent.mkdir(parents=True, exist_ok=True)
    Path(report_path).write_text(json.dumps(report, indent=2) + "\n")
    return report


def print_report(report: Dict) -> None:
    """Print the test results as a small table."""
    print(f"\nTest period ({report['data']['test']} transactions), threshold {report['threshold']:.3f}")
    print(f"{'model':22} {'PR-AUC':>7} {'precision':>9} {'recall':>7} {'F1':>6} {'alerts':>7} {'$ caught':>8}")
    for name, m in report["test"].items():
        pr = "-" if m["pr_auc"] is None else f"{m['pr_auc']:.3f}"
        print(f"{name:22} {pr:>7} {m['precision']:>9.3f} {m['recall']:>7.3f} {m['f1']:>6.3f} "
              f"{m['alert_rate']:>7.2%} {m['fraud_dollars_caught']:>8.1%}")


def main() -> None:
    """Command line entry point."""
    parser = argparse.ArgumentParser(description="Train the fraud model.")
    parser.add_argument("--out", default="models/fraudnet")
    parser.add_argument("--report", default="reports/metrics.json")
    parser.add_argument("--epochs", type=int, default=TrainConfig.epochs)
    parser.add_argument("--cards", type=int, default=SimulationConfig.n_cards)
    parser.add_argument("--seed", type=int, default=SimulationConfig.seed)
    args = parser.parse_args()
    report = run(replace(SimulationConfig(), n_cards=args.cards, seed=args.seed),
                 replace(TrainConfig(), epochs=args.epochs), args.out, args.report)
    print_report(report)


if __name__ == "__main__":
    main()
