"""Metrics and baselines.

Fraud is rare (well under 1% of transactions), so accuracy is meaningless: a
model that never flags anything is 99.7% "accurate". We report:

* **PR-AUC** (average precision): ranking quality where positives are rare
* **precision / recall / F1** at the chosen alert threshold
* **alert rate**: share of all transactions sent to analysts (their workload)
* **fraud $ caught**: share of fraudulent *dollars* that were flagged
* **recall per fraud scenario**: which attack patterns slip through

Two baselines show what the neural network adds: a hand-written rules engine
and a logistic regression on the same features.
"""

from __future__ import annotations

import math
from typing import Dict, Optional

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, precision_recall_curve, roc_auc_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from .config import CATEGORY_FEATURE, NUMERIC_FEATURES


def best_f1_threshold(labels: np.ndarray, scores: np.ndarray) -> float:
    """The score cut-off that maximises F1.

    Args:
        labels: 0/1 ground truth.
        scores: Model scores (higher = more likely fraud).

    Preconditions:
        ``labels`` contains at least one positive.

    Returns:
        float: The threshold.
    """
    assert labels.sum() > 0, "best_f1_threshold: need at least one fraud example"
    precision, recall, thresholds = precision_recall_curve(labels, scores)
    f1 = 2 * precision[:-1] * recall[:-1] / np.clip(precision[:-1] + recall[:-1], 1e-12, None)
    return float(thresholds[int(np.argmax(f1))])


def alert_metrics(frame: pd.DataFrame, flagged: np.ndarray,
                  scores: Optional[np.ndarray] = None) -> Dict[str, object]:
    """Everything we report for one model on one dataset.

    Args:
        frame: Rows with ``is_fraud``, ``amount`` and ``fraud_type``.
        flagged: Boolean alert decision per row.
        scores: Continuous scores, if the model has them (enables PR-AUC / ROC-AUC).

    Preconditions:
        ``flagged`` (and ``scores``) have one entry per row of ``frame``.

    Returns:
        dict: Metric name -> value (rounded for reporting).
    """
    assert len(flagged) == len(frame), "alert_metrics: one decision per row"
    labels = frame["is_fraud"].to_numpy().astype(int)
    flagged = np.asarray(flagged, dtype=bool)
    tp = int((flagged & (labels == 1)).sum())
    fp = int((flagged & (labels == 0)).sum())
    fn = int((~flagged & (labels == 1)).sum())
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    fraud_dollars = frame.loc[labels == 1, "amount"].sum()
    caught_dollars = frame.loc[(labels == 1) & flagged, "amount"].sum()
    by_type = {
        name: round(float(flagged[(frame["fraud_type"] == name).to_numpy()].mean()), 3)
        for name in sorted(frame.loc[labels == 1, "fraud_type"].unique())
    }
    metrics: Dict[str, object] = {
        "transactions": int(len(frame)),
        "fraud": int(labels.sum()),
        "pr_auc": None,
        "roc_auc": None,
        "precision": round(precision, 3),
        "recall": round(recall, 3),
        "f1": round(f1, 3),
        "alert_rate": round(float(flagged.mean()), 4),
        "fraud_dollars_caught": round(float(caught_dollars / fraud_dollars), 3) if fraud_dollars else 0.0,
        "recall_by_scenario": by_type,
    }
    if scores is not None:
        metrics["pr_auc"] = round(float(average_precision_score(labels, scores)), 3)
        metrics["roc_auc"] = round(float(roc_auc_score(labels, scores)), 4)
    return metrics


def rules_baseline(frame: pd.DataFrame) -> np.ndarray:
    """A typical first-generation rules engine.

    Flags a transaction if it is over $500, more than 300 km from the card's
    usual location, or follows two or more sub-$5 charges in the past hour.

    Args:
        frame: Feature table.

    Returns:
        numpy.ndarray: Boolean alert decision per row.
    """
    far = frame["log_distance_from_home_km"] > math.log1p(300)
    return ((frame["amount"] > 500) | far | (frame["small_txn_count_1h"] >= 2)).to_numpy()


def logistic_baseline(train: pd.DataFrame) -> Pipeline:
    """Fit a class-weighted logistic regression on the same features as the network.

    Args:
        train: Training rows.

    Returns:
        sklearn.pipeline.Pipeline: Fitted model (``predict_proba`` gives scores).
    """
    columns = list(NUMERIC_FEATURES) + [CATEGORY_FEATURE]
    model = Pipeline([
        ("prep", ColumnTransformer([
            ("numeric", StandardScaler(), list(NUMERIC_FEATURES)),
            ("category", OneHotEncoder(handle_unknown="ignore"), [CATEGORY_FEATURE]),
        ])),
        ("clf", LogisticRegression(class_weight="balanced", max_iter=2000)),
    ])
    model.fit(train[columns], train["is_fraud"].astype(int))
    return model
