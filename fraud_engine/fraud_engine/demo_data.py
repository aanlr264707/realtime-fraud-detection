"""Generate demo data for the analyst dashboard, from the real pipeline.

Runs the simulator through the trained model (stream worker, in memory) and the
compromise detector, then plays analyst: alerts older than two days are
reviewed with the ground-truth outcome (and fraud category). The alerts API's
demo mode (``npm run demo``) serves the result and replays the newest alerts
live, so the dashboard works without Kafka or MongoDB.

Usage::

    python -m fraud_engine.demo_data --out ../alerts-api/demo
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from .compromise import DetectorConfig, replay
from .scoring import Scorer
from .simulator import FRAUD_CATEGORY, SimulationConfig, Simulator
from .stream.alerts import InMemoryAlertStore
from .stream.messaging import InMemorySink, InMemorySource
from .stream.worker import StreamWorker

DAY = 86_400.0
ANALYSTS = ("ana.r", "j.miller", "k.okafor")
DEMO_DAYS = 10          # alerts from the last N simulated days
REVIEWED_AFTER = 2      # alerts older than this many days have been reviewed


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


def build(model_dir: str) -> Dict[str, Any]:
    """Run the pipeline and return the demo dataset.

    Args:
        model_dir: Trained model bundle.

    Returns:
        dict: ``alerts``, ``compromises`` and ``meta`` (simulation end time).
    """
    simulator = Simulator(SimulationConfig())
    transactions = simulator.transactions()
    truth = {t.transaction_id: t for t in transactions}
    end = simulator.t0 + simulator.config.days * DAY

    store = InMemoryAlertStore()
    StreamWorker(InMemorySource([t.to_event() for t in transactions]), InMemorySink(),
                 Scorer.from_directory(model_dir), store).run(idle_timeout=0)

    alerts: List[Dict[str, Any]] = []
    for index, alert in enumerate(sorted(store.alerts.values(), key=lambda a: a["transaction_id"])):
        txn = truth[alert["transaction_id"]]
        if txn.timestamp < end - DEMO_DAYS * DAY:
            continue
        alert = {**alert, "created_at": iso(txn.timestamp + 2), "updated_at": iso(txn.timestamp + 2)}
        if txn.timestamp < end - REVIEWED_AFTER * DAY:
            reviewed_at = iso(txn.timestamp + 3600 * (2 + index % 20))
            analyst = ANALYSTS[index % len(ANALYSTS)]
            event: Dict[str, Any] = {"analyst": analyst, "at": reviewed_at}
            if txn.is_fraud:
                category = FRAUD_CATEGORY[txn.fraud_type]
                alert.update(status="confirmed_fraud", fraud_category=category)
                event.update(status="confirmed_fraud", fraudCategory=category)
            else:
                alert["status"] = "false_positive"
                event.update(status="false_positive", note="Cardholder confirmed the purchase")
            alert.update(updated_at=reviewed_at, history=[event])
        alerts.append(alert)

    detector = replay(simulator, transactions, DetectorConfig())
    compromises = [c.to_document() for c in sorted(detector.flagged.values(), key=lambda c: c.detected_at)]
    return {"alerts": alerts, "compromises": compromises, "meta": {"sim_end": end}}


def main() -> None:
    """Command line entry point."""
    parser = argparse.ArgumentParser(description="Generate dashboard demo data from the real pipeline.")
    parser.add_argument("--out", default="../alerts-api/demo")
    parser.add_argument("--model-dir", default="models/fraudnet")
    args = parser.parse_args()
    data = build(args.model_dir)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for name in ("alerts", "compromises", "meta"):
        (out / f"{name}.json").write_text(json.dumps(data[name], indent=1) + "\n")
    reviewed = sum(a["status"] != "open" for a in data["alerts"])
    print(f"Wrote {len(data['alerts'])} alerts ({reviewed} reviewed) and "
          f"{len(data['compromises'])} suspected skimmers to {out}")


if __name__ == "__main__":
    main()
