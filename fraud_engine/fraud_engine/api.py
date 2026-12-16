"""FastAPI scoring service.

Run it::

    uvicorn fraud_engine.api:app --port 8000          # model from MODEL_DIR (default models/fraudnet)

Endpoints:

* ``GET  /health``          liveness plus the loaded model version
* ``GET  /v1/model``        model metadata and its test metrics
* ``POST /v1/score``        score one transaction
* ``POST /v1/score/batch``  score up to 1,000 transactions, in the order given

This service keeps per-card feature state in memory, so it is a single-instance
API (handy for testing and demos). The horizontally scalable path is the Kafka
stream worker, where each worker owns the cards on its partitions.
"""

from __future__ import annotations

import os
from typing import List, Literal, Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import __version__
from .scoring import Scorer

DEFAULT_MODEL_DIR = os.environ.get("MODEL_DIR", "models/fraudnet")
MAX_BATCH = 1000


class TransactionIn(BaseModel):
    """A card authorisation as sent by the payment switch."""

    transaction_id: str = Field(min_length=1, max_length=64)
    timestamp: float = Field(ge=0, description="Unix seconds")
    card_id: str = Field(min_length=1, max_length=64)
    merchant_id: str = Field(min_length=1, max_length=64)
    merchant_category: str = Field(min_length=1, max_length=40)
    amount: float = Field(gt=0, le=1_000_000)
    channel: Literal["online", "in_store"]
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class ReasonOut(BaseModel):
    feature: str
    description: str
    contribution: float


class ScoreOut(BaseModel):
    transaction_id: str
    fraud_probability: float
    is_alert: bool
    threshold: float
    model_version: str
    reasons: List[ReasonOut]
    scored_at: str


def create_app(scorer: Optional[Scorer] = None, model_dir: str = DEFAULT_MODEL_DIR) -> FastAPI:
    """Build the API around a scorer.

    Args:
        scorer: A ready scorer (tests pass one in); loaded from ``model_dir`` if omitted.
        model_dir: Model bundle folder.

    Returns:
        fastapi.FastAPI: The application.
    """
    scorer = scorer or Scorer.from_directory(model_dir)
    app = FastAPI(title="Fraud scoring service", version=__version__)

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "model_version": scorer.version, "cards_tracked": len(scorer.store)}

    @app.get("/v1/model")
    def model_info() -> dict:
        keys = ("version", "trained_at", "threshold", "numeric_features", "category_vocab", "test_metrics")
        return {key: scorer.metadata.get(key) for key in keys}

    @app.post("/v1/score", response_model=ScoreOut)
    def score(txn: TransactionIn) -> dict:
        with scorer.lock:
            return scorer.score(txn.model_dump()).to_dict()

    @app.post("/v1/score/batch", response_model=List[ScoreOut])
    def score_batch(txns: List[TransactionIn]) -> List[dict]:
        if len(txns) > MAX_BATCH:
            raise HTTPException(status_code=413, detail=f"batch is limited to {MAX_BATCH} transactions")
        with scorer.lock:
            return [scorer.score(t.model_dump()).to_dict() for t in txns]

    return app


def _lazy_app() -> FastAPI:
    """App for ``uvicorn fraud_engine.api:app``."""
    return create_app()


def __getattr__(name: str):  # loads the model only when ``app`` is actually requested
    if name == "app":
        return _lazy_app()
    raise AttributeError(name)
