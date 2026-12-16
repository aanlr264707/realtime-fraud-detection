"""Storage for suspected skimmers (compromised merchants) and their reissue lists.

Each document is keyed by merchant id. Writes use ``$setOnInsert``, so a
restarted detector that re-flags a merchant never resets an analyst's review.
"""

from __future__ import annotations

from typing import Any, Dict, Protocol


class CompromiseStore(Protocol):
    def save(self, document: Dict[str, Any]) -> None:
        """Store a compromise (idempotent)."""


class InMemoryCompromiseStore:
    """Dict-backed store for tests."""

    def __init__(self) -> None:
        self.documents: Dict[str, Dict[str, Any]] = {}

    def save(self, document: Dict[str, Any]) -> None:
        self.documents.setdefault(document["_id"], document)


class MongoCompromiseStore:
    """The ``compromises`` collection in MongoDB (read by the Node.js alerts API).

    Args:
        collection: A pymongo collection (``client[db]["compromises"]``).
    """

    def __init__(self, collection: Any):
        self.collection = collection
        collection.create_index([("detected_at", -1)])

    @classmethod
    def connect(cls, url: str, database: str = "fraud") -> "MongoCompromiseStore":
        from pymongo import MongoClient
        return cls(MongoClient(url, serverSelectionTimeoutMS=10_000)[database]["compromises"])

    def save(self, document: Dict[str, Any]) -> None:
        self.collection.update_one({"_id": document["_id"]}, {"$setOnInsert": document}, upsert=True)
