"""Fraud alerts: what analysts review.

Alerts live in MongoDB: each one is a self-contained document (transaction,
score, reason codes, review status) that analysts filter and update, and the
reason list varies in length, so a document store fits well. The Node.js
alerts API reads and updates the same collection.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Mapping, Protocol

from ..scoring import ScoreResult

ALERT_FIELDS = ("card_id", "merchant_id", "merchant_category", "amount", "channel", "latitude", "longitude")


def build_alert(event: Mapping[str, Any], result: ScoreResult) -> Dict[str, Any]:
    """The MongoDB document for one alert.

    The transaction id is the document ``_id``, so writing the same alert twice
    (a Kafka redelivery) can never create a duplicate.

    Args:
        event: The transaction event.
        result: Its score.

    Returns:
        dict: The alert document.
    """
    now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    return {
        "_id": result.transaction_id,
        "transaction_id": result.transaction_id,
        **{key: event[key] for key in ALERT_FIELDS},
        "transaction_time": datetime.fromtimestamp(float(event["timestamp"]), timezone.utc)
        .isoformat(timespec="seconds"),
        "fraud_probability": result.fraud_probability,
        "threshold": result.threshold,
        "model_version": result.model_version,
        "reasons": [vars(reason) for reason in result.reasons],
        "status": "open",
        "created_at": now,
        "updated_at": now,
    }


class AlertStore(Protocol):
    def save(self, alert: Dict[str, Any]) -> None:
        """Store an alert (idempotent)."""


class InMemoryAlertStore:
    """Dict-backed store for tests."""

    def __init__(self) -> None:
        self.alerts: Dict[str, Dict[str, Any]] = {}

    def save(self, alert: Dict[str, Any]) -> None:
        self.alerts.setdefault(alert["_id"], alert)


class MongoAlertStore:
    """The ``alerts`` collection in MongoDB.

    Args:
        collection: A pymongo collection (``client[db]["alerts"]``).
    """

    def __init__(self, collection: Any):
        self.collection = collection
        collection.create_index([("status", 1), ("created_at", -1)])
        collection.create_index([("fraud_probability", -1)])
        collection.create_index([("card_id", 1)])

    @classmethod
    def connect(cls, url: str, database: str = "fraud") -> "MongoAlertStore":
        from pymongo import MongoClient
        return cls(MongoClient(url, serverSelectionTimeoutMS=10_000)[database]["alerts"])

    def save(self, alert: Dict[str, Any]) -> None:
        # $setOnInsert: a redelivered alert never resets an analyst's review.
        self.collection.update_one({"_id": alert["_id"]}, {"$setOnInsert": alert}, upsert=True)
