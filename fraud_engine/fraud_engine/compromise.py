"""Find compromised terminals (skimmers) with common-point-of-purchase analysis.

Why this exists
    Skimmed cards are invisible to the transaction model: the copies are spent
    in the owner's own city at believable amounts, and every skimmer exposes
    several times more healthy cards than it ends up victimising, so a
    per-transaction "visited a suspicious merchant" feature only adds noise
    (we tried; see the README). Card issuers catch skimming one level up: they
    find the *merchant* that the victims have in common, then reissue every
    card that was used there.

How it decides
    Only **counterfeit** fraud reports count (a copied card used in person);
    online fraud says nothing about which terminal was compromised. For each
    merchant a new victim had visited in the 21 days before their fraud, the
    detector looks for a one-week window in which at least ``min_victims``
    confirmed victims shopped there, then asks whether that is more than the
    merchant's normal traffic explains:

        local victims  L = counterfeit victims who shopped anywhere within 60 km then
        share          p = merchant's distinct customers / all local customers that week
        p-value          = P(Binomial(L, p) >= victims seen at this merchant)

    A merchant that half the town uses anyway (high ``p``) needs many victims to
    stand out; a gas pump that a small share of locals use but most victims
    used is flagged. Below ``alpha`` the merchant becomes a ``Compromise``,
    listing the cards used there since the window began: the reissue list.

Usage::

    python -m fraud_engine.compromise           # evaluate on simulated data -> reports/compromise.json
"""

from __future__ import annotations

import argparse
import heapq
import json
import math
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Deque, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from .simulator import SimulationConfig, Simulator, Transaction, haversine_km

DAY = 86_400.0
COUNTERFEIT = "counterfeit"


@dataclass(frozen=True)
class DetectorConfig:
    """Tuning of the compromise test.

    Attributes:
        lookback_days: A victim's in-store visits this long before their fraud are suspects.
        window_days: Victims must have shopped at the merchant within one window this long.
        recent_days: Reports older than this stop counting.
        local_km: Radius that defines "local" cards and victims for the share test.
        retention_days: How long visit history is kept. Must cover recent + lookback + window,
            or old victims' windows would see no merchant traffic at all.
        min_victims: Fewest victims in one window before a merchant is even tested.
        alpha: p-value below which a merchant is flagged (lower = fewer, surer flags).
    """

    lookback_days: float = 21
    window_days: float = 7
    recent_days: float = 30
    local_km: float = 60
    retention_days: float = 60
    min_victims: int = 3
    alpha: float = 1e-4


@dataclass(frozen=True)
class Compromise:
    """A merchant believed to have a skimmer, and the cards to reissue."""

    merchant_id: str
    latitude: float
    longitude: float
    window_start: float
    window_end: float
    detected_at: float
    victims: List[str]
    local_victims: int
    merchant_customers: int
    local_customers: int
    p_value: float
    exposed_cards: List[str] = field(default_factory=list)

    def to_document(self) -> Dict[str, Any]:
        """The MongoDB / Kafka representation (merchant id is the document id)."""
        doc = asdict(self)
        doc["_id"] = self.merchant_id
        doc["exposed_count"] = len(self.exposed_cards)
        doc["status"] = "open"
        return doc


def binomial_tail(k: int, n: int, p: float) -> float:
    """P(X >= k) for X ~ Binomial(n, p), computed exactly.

    Args:
        k: Observed successes.
        n: Trials.
        p: Success probability.

    Preconditions:
        ``0 <= p <= 1`` and ``n >= 0``.

    Returns:
        float: The upper-tail probability (1.0 when ``k <= 0``, 0.0 when ``k > n``).
    """
    assert 0.0 <= p <= 1.0 and n >= 0, "binomial_tail: need 0 <= p <= 1 and n >= 0"
    if k <= 0:
        return 1.0
    if k > n:
        return 0.0
    if p in (0.0, 1.0):
        return 1.0 if p == 1.0 else 0.0
    return min(1.0, sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k, n + 1)))


class CompromiseDetector:
    """Keeps merchant traffic and counterfeit-victim history; flags likely skimmers.

    Feed it every transaction (``observe``) and every confirmed fraud report
    (``report``), in roughly time order. It needs *all* transactions, so in the
    streaming system it runs as one service with its own consumer group.

    Args:
        config: Test settings.
    """

    def __init__(self, config: Optional[DetectorConfig] = None):
        self.config = config or DetectorConfig()
        needed = self.config.recent_days + self.config.lookback_days + self.config.window_days
        assert self.config.retention_days >= needed, \
            "CompromiseDetector: retention_days must be at least recent + lookback + window days"
        self.merchant_visits: Dict[str, Deque[Tuple[float, str]]] = {}
        self.card_visits: Dict[str, Deque[Tuple[float, str]]] = {}
        self.locations: Dict[str, Tuple[float, float]] = {}
        self.victims: Deque[Tuple[float, str, List[Tuple[str, float]]]] = deque()
        self.flagged: Dict[str, Compromise] = {}
        self._neighbors: Dict[str, List[str]] = {}
        self._neighbors_known = 0
        self._now = 0.0

    # --- input -------------------------------------------------------------------------

    def observe(self, txn: Mapping[str, Any]) -> None:
        """Record one transaction (only in-store visits matter).

        Args:
            txn: Transaction event.
        """
        ts = float(txn["timestamp"])
        self._now = max(self._now, ts)
        if txn["channel"] != "in_store":
            return
        merchant, card = str(txn["merchant_id"]), str(txn["card_id"])
        self.locations.setdefault(merchant, (float(txn["latitude"]), float(txn["longitude"])))
        self.merchant_visits.setdefault(merchant, deque()).append((ts, card))
        self.card_visits.setdefault(card, deque()).append((ts, merchant))
        self._trim(self.merchant_visits[merchant], ts)
        self._trim(self.card_visits[card], ts)

    def report(self, event: Mapping[str, Any]) -> List[Compromise]:
        """Apply a confirmed fraud report; return merchants newly flagged because of it.

        Args:
            event: ``fraud.feedback`` message with ``card_id``, ``fraud_category``,
                ``fraud_at`` and ``reported_at``.

        Returns:
            list[Compromise]: New compromises (each merchant is flagged at most once).
        """
        if event.get("fraud_category") != COUNTERFEIT:
            return []
        card = str(event["card_id"])
        fraud_at = float(event["fraud_at"])
        now = max(float(event.get("reported_at", fraud_at)), self._now)
        lookback = self.config.lookback_days * DAY
        visits = [(m, ts) for ts, m in self.card_visits.get(card, ()) if fraud_at - lookback <= ts < fraud_at]
        self.victims.append((now, card, visits))
        while self.victims and now - self.victims[0][0] > self.config.recent_days * DAY:
            self.victims.popleft()
        found = []
        for merchant in sorted({m for m, _ in visits} - set(self.flagged)):
            compromise = self._test(merchant, now)
            if compromise is not None:
                self.flagged[merchant] = compromise
                found.append(compromise)
        return found

    # --- the test ----------------------------------------------------------------------

    def _trim(self, log: Deque[Tuple[float, str]], now: float) -> None:
        while log and now - log[0][0] > self.config.retention_days * DAY:
            log.popleft()

    def _local_merchants(self, merchant: str) -> List[str]:
        if len(self.locations) != self._neighbors_known:      # new merchants seen: rebuild lazily
            self._neighbors, self._neighbors_known = {}, len(self.locations)
        if merchant not in self._neighbors:
            lat, lon = self.locations[merchant]
            self._neighbors[merchant] = [m for m, (la, lo) in self.locations.items()
                                         if haversine_km(lat, lon, la, lo) <= self.config.local_km]
        return self._neighbors[merchant]

    @staticmethod
    def _customers(log: Sequence[Tuple[float, str]], start: float, end: float) -> Set[str]:
        return {card for ts, card in log if start <= ts <= end}

    def _test(self, merchant: str, now: float) -> Optional[Compromise]:
        cfg = self.config
        window, lookback = cfg.window_days * DAY, cfg.lookback_days * DAY
        hits = sorted((ts, card) for _, card, visits in self.victims for m, ts in visits if m == merchant)
        if len({card for _, card in hits}) < cfg.min_victims:
            return None
        local = set(self._local_merchants(merchant))
        log = self.merchant_visits.get(merchant, ())
        best: Optional[Tuple[float, float, Set[str], int, int, int]] = None
        for start, _ in hits:
            end = start + window
            victims = {card for ts, card in hits if start <= ts <= end}
            if len(victims) < cfg.min_victims:
                continue
            local_victims = sum(1 for _, _, visits in self.victims
                                if any(m in local and start - lookback <= ts <= end for m, ts in visits))
            customers = len(self._customers(log, start, end))
            if customers < len(victims) or now - start > cfg.retention_days * DAY:
                continue  # traffic for this window is incomplete: don't guess
            local_customers = len(set().union(*(self._customers(self.merchant_visits.get(m, ()), start, end)
                                                for m in local)))
            share = min(1.0, customers / max(local_customers, 1))
            p_value = binomial_tail(len(victims), max(local_victims, len(victims)), share)
            if best is None or p_value < best[0]:
                best = (p_value, start, victims, local_victims, customers, local_customers)
        if best is None or best[0] >= cfg.alpha:
            return None
        p_value, start, victims, local_victims, customers, local_customers = best
        exposed = sorted(self._customers(log, start - DAY, now))
        lat, lon = self.locations[merchant]
        return Compromise(merchant, lat, lon, start, start + window, now, sorted(victims), local_victims,
                          customers, local_customers, p_value, exposed)


# --- offline evaluation --------------------------------------------------------------------

def replay(simulator: Simulator, transactions: Sequence[Transaction], config: DetectorConfig) -> CompromiseDetector:
    """Feed simulated transactions and fraud reports through a detector, in time order.

    Args:
        simulator: Supplies the fraud reports.
        transactions: Output of ``simulator.transactions()``.
        config: Detector settings.

    Returns:
        CompromiseDetector: The detector after the whole stream.
    """
    detector = CompromiseDetector(config)
    pending = [(r.reported_at, i, r) for i, r in enumerate(simulator.fraud_reports(list(transactions)))]
    heapq.heapify(pending)
    for txn in transactions:
        while pending and pending[0][0] <= txn.timestamp:
            detector.report(heapq.heappop(pending)[2].to_event())
        detector.observe(txn.to_event())
    return detector


def evaluate(simulator: Simulator, transactions: Sequence[Transaction], config: DetectorConfig) -> Dict[str, Any]:
    """Score a detector setting against the simulator's ground truth.

    "Prevented" assumes every exposed card is reissued at detection time, so
    later skimming fraud on those cards fails.

    Args:
        simulator: Knows where the skimmers really were.
        transactions: The simulated stream.
        config: Detector settings.

    Returns:
        dict: Skimmers found, false flags, detection delay, cards reissued, fraud prevented.
    """
    detector = replay(simulator, transactions, config)
    truth = {s.merchant_id: s for s in simulator.skimmers}
    found = {m: c for m, c in detector.flagged.items() if m in truth}
    reissue_at: Dict[str, float] = {}
    for compromise in detector.flagged.values():
        for card in compromise.exposed_cards:
            reissue_at[card] = min(reissue_at.get(card, compromise.detected_at), compromise.detected_at)
    skim = [t for t in transactions if t.fraud_type == "local_skimming"]
    prevented = [t for t in skim if t.card_id in reissue_at and t.timestamp >= reissue_at[t.card_id]]
    skim_dollars = sum(t.amount for t in skim)
    return {
        "alpha": config.alpha,
        "skimmers": len(truth),
        "skimmers_found": len(found),
        "false_merchant_flags": len(detector.flagged) - len(found),
        "days_to_detect": sorted(round((c.detected_at - truth[m].start) / DAY, 1) for m, c in found.items()),
        "cards_reissued": len(reissue_at),
        "skimming_victims": len({t.card_id for t in skim}),
        "victims_reissued": len({t.card_id for t in skim if t.card_id in reissue_at}),
        "skimming_transactions": len(skim),
        "skimming_transactions_prevented": len(prevented),
        "skimming_dollars": round(skim_dollars, 2),
        "skimming_dollars_prevented": round(sum(t.amount for t in prevented), 2),
        "share_of_skimming_dollars_prevented": round(sum(t.amount for t in prevented) / skim_dollars, 3)
        if skim_dollars else 0.0,
    }


def main() -> None:
    """Command line: evaluate several operating points and write a report."""
    parser = argparse.ArgumentParser(description="Evaluate the skimmer (compromise) detector.")
    parser.add_argument("--report", default="reports/compromise.json")
    parser.add_argument("--alphas", default="1e-3,1e-4,1e-5")
    args = parser.parse_args()
    simulator = Simulator(SimulationConfig())
    transactions = simulator.transactions()
    results = [evaluate(simulator, transactions, DetectorConfig(alpha=float(a))) for a in args.alphas.split(",")]
    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report).write_text(json.dumps({"operating_points": results}, indent=2) + "\n")
    print(f"{'alpha':>7} {'found':>6} {'false flags':>11} {'reissued':>8} {'victims reissued':>16} {'$ prevented':>11}")
    for r in results:
        print(f"{r['alpha']:>7g} {r['skimmers_found']:>3}/{r['skimmers']:<2} {r['false_merchant_flags']:>11} "
              f"{r['cards_reissued']:>8} {r['victims_reissued']:>9}/{r['skimming_victims']:<6} "
              f"{r['share_of_skimming_dollars_prevented']:>10.0%}")


if __name__ == "__main__":
    main()
