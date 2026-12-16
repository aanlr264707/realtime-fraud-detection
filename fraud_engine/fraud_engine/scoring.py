"""Score one live transaction: features -> model -> decision -> reason codes.

Reason codes matter in fraud work: an analyst (or a customer calling in) needs
to know *why* a payment was stopped. We use gradient x input attribution: how
much each feature, relative to its training average, pushed this transaction's
score up. It's cheap enough to run on every alert.
"""

from __future__ import annotations

import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Optional

import torch

from .config import FEATURE_REASONS, NUMERIC_FEATURES
from .features import FeatureStore
from .registry import load_bundle

MAX_REASONS = 3


@dataclass(frozen=True)
class Reason:
    feature: str
    description: str
    contribution: float


@dataclass(frozen=True)
class ScoreResult:
    """The scoring service's answer for one transaction."""

    transaction_id: str
    fraud_probability: float
    is_alert: bool
    threshold: float
    model_version: str
    reasons: List[Reason] = field(default_factory=list)
    scored_at: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class Scorer:
    """Holds the model, its metadata and the live per-card feature state.

    Not safe for concurrent use on its own: callers serialise access (the API
    uses a lock; each stream worker owns its own scorer and partitions).

    Args:
        model: Trained FraudNet.
        metadata: Bundle metadata (threshold, feature order, vocabulary, means).
        store: Feature state to use (a fresh one by default).
    """

    def __init__(self, model: torch.nn.Module, metadata: Mapping[str, Any],
                 store: Optional[FeatureStore] = None):
        assert list(metadata["numeric_features"]) == list(NUMERIC_FEATURES), \
            "Scorer: model was trained on a different feature list"
        self.model = model.eval()
        self.metadata = dict(metadata)
        self.threshold = float(metadata["threshold"])
        self.version = str(metadata["version"])
        self.vocab = {name: i for i, name in enumerate(metadata["category_vocab"])}
        self.mean = torch.tensor(metadata["feature_mean"], dtype=torch.float32)
        self.store = store or FeatureStore()
        self.lock = threading.Lock()

    @classmethod
    def from_directory(cls, directory: str) -> "Scorer":
        """Load a scorer from a model bundle folder."""
        model, metadata = load_bundle(directory)
        return cls(model, metadata)

    def _inputs(self, features: Mapping[str, Any]):
        numeric = torch.tensor([[float(features[name]) for name in NUMERIC_FEATURES]], dtype=torch.float32)
        category = torch.tensor([self.vocab.get(str(features["merchant_category"]), 0)], dtype=torch.long)
        return numeric, category

    def explain(self, features: Mapping[str, Any]) -> List[Reason]:
        """Top features pushing this transaction's score up (gradient x input).

        The wording follows the direction of the value: a below-average amount
        that raises the score is reported as a small amount, never a large one.

        Args:
            features: Output of ``FeatureStore.process``.

        Returns:
            list[Reason]: Up to three reasons, strongest first, one per description.
        """
        numeric, category = self._inputs(features)
        numeric.requires_grad_(True)
        self.model(numeric, category).sum().backward()
        offset = numeric.detach()[0] - self.mean
        contributions = (numeric.grad[0] * offset).tolist()
        rows = zip(NUMERIC_FEATURES, contributions, offset.tolist(), strict=True)
        ranked = sorted(rows, key=lambda row: row[1], reverse=True)
        reasons: List[Reason] = []
        for name, value, offset in ranked:
            if value <= 0 or len(reasons) == MAX_REASONS:
                break
            above, below = FEATURE_REASONS[name]
            description = above if offset > 0 else below
            if description and all(r.description != description for r in reasons):
                reasons.append(Reason(name, description, round(value, 3)))
        return reasons

    def score(self, txn: Mapping[str, Any]) -> ScoreResult:
        """Update the card's state with ``txn`` and score it.

        Args:
            txn: Transaction event (see ``simulator.Transaction.to_event``).

        Returns:
            ScoreResult: Probability, alert decision and, for alerts, reason codes.
        """
        features = self.store.process(txn)
        numeric, category = self._inputs(features)
        with torch.no_grad():
            probability = float(torch.sigmoid(self.model(numeric, category))[0])
        is_alert = probability >= self.threshold
        return ScoreResult(
            transaction_id=str(txn["transaction_id"]),
            fraud_probability=round(probability, 6),
            is_alert=is_alert,
            threshold=self.threshold,
            model_version=self.version,
            reasons=self.explain(features) if is_alert else [],
            scored_at=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        )
