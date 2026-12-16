"""Synthetic card transactions with labelled fraud.

Real fraud data is private, so the platform is developed against a simulator
that reproduces the patterns fraud teams actually see:

Fraud scenarios
    * ``card_testing``      a burst of tiny online "probe" charges, then a large cash-out
    * ``stolen_card_spree`` many in-store purchases in a distant city, at inflated amounts
    * ``account_takeover``  online purchases at new merchants, often at night, from far away
    * ``cloned_card``       an in-store charge in another city minutes after a genuine one
    * ``local_skimming``    a skimmer on a gas pump or checkout terminal copies every card
                            used there for a few days; days later the copies are spent in
                            the owners' own city at believable amounts. Invisible in any one
                            card's history: the signal is that many victims share a merchant.

Legitimate behaviour that *looks* risky (so simple rules have false positives)
    * cardholders travel and shop in other cities for a few days
    * some genuine online purchases appear to come from elsewhere (VPNs, mobile networks)
    * occasional genuine big-ticket purchases (electronics, jewelry)

Fraud is also *reported* (by the cardholder or an analyst) one to four days after
it starts, like a chargeback. Those reports are the only labels the live system
ever sees, and they drive the "common point of purchase" features.

Everything is driven by seeded random generators, so a given config always
produces exactly the same data.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Dict, Iterator, List, Optional, Tuple

import numpy as np

from .config import CATEGORIES, CATEGORY_MEDIAN_AMOUNT, CATEGORY_WEIGHTS, CITIES, ONLINE_CATEGORIES

# Per-card scenarios (local skimming is generated from skimmers instead, see _skimming_fraud).
FRAUD_SCENARIOS: Tuple[Tuple[str, float], ...] = (
    ("card_testing", 0.30),
    ("stolen_card_spree", 0.30),
    ("account_takeover", 0.22),
    ("cloned_card", 0.18),
)
ALL_FRAUD_TYPES: Tuple[str, ...] = tuple(name for name, _ in FRAUD_SCENARIOS) + ("local_skimming",)

# How analysts code confirmed fraud (the card networks' categories). Only *counterfeit*
# fraud (a copied card used in person) points at a compromised terminal.
FRAUD_CATEGORY: Dict[str, str] = {
    "local_skimming": "counterfeit",
    "cloned_card": "counterfeit",
    "card_testing": "card_not_present",
    "account_takeover": "card_not_present",
    "stolen_card_spree": "lost_stolen",
}
SKIM_CATEGORIES: Tuple[str, ...] = ("gas", "grocery", "restaurant")
ELSEWHERE_ONLINE_RATE = 0.06  # genuine online purchases whose IP location is another city
MINUTE = 60.0
HOUR = 3600.0
DAY = 86_400.0


@dataclass(frozen=True)
class SimulationConfig:
    """Size and randomness of a simulated dataset.

    Attributes:
        n_cards: Number of cardholders.
        n_extra_merchants: Merchants added on top of one per (city, category).
        days: Length of the simulation.
        start: Timestamp of the first day (UTC midnight).
        fraud_card_rate: Share of cards that suffer one fraud episode.
        travel_card_rate: Share of cards whose owner takes a genuine trip.
        big_purchase_rate: Chance that a genuine transaction is a big-ticket outlier.
        n_skimmers: Merchants that get a card skimmer at some point.
        skim_capture_rate: Share of cards used at a skimmer that are later spent by fraudsters.
        report_delay_days: (min, max) days between fraud starting and it being reported.
        seed: Random seed.
    """

    n_cards: int = 5000
    n_extra_merchants: int = 1200
    days: int = 60
    start: datetime = datetime(2026, 1, 1, tzinfo=timezone.utc)
    fraud_card_rate: float = 0.06
    travel_card_rate: float = 0.10
    big_purchase_rate: float = 0.004
    n_skimmers: int = 10
    skim_capture_rate: float = 0.3
    report_delay_days: Tuple[float, float] = (1.0, 4.0)
    seed: int = 7


@dataclass(frozen=True)
class Skimmer:
    """A compromised terminal: it copies every card used at the merchant in the window."""

    merchant_id: str
    start: float
    end: float


@dataclass(frozen=True)
class FraudReport:
    """Fraud on a card becoming known (chargeback, cardholder call, analyst confirmation).

    Attributes:
        card_id: The affected card.
        transaction_id: The first fraudulent transaction of the episode.
        fraud_at: When the fraud started (timestamp of that transaction).
        reported_at: When the report arrives; nothing may use it before this.
        fraud_category: ``counterfeit``, ``card_not_present`` or ``lost_stolen``.
    """

    card_id: str
    transaction_id: str
    fraud_at: float
    reported_at: float
    fraud_category: str

    def to_event(self) -> Dict[str, object]:
        """The report as a ``fraud.feedback`` message (same shape the alerts API publishes)."""
        return {"type": "fraud_confirmed", "card_id": self.card_id, "transaction_id": self.transaction_id,
                "fraud_category": self.fraud_category, "fraud_at": self.fraud_at,
                "reported_at": self.reported_at, "source": "chargeback", "analyst": None}


@dataclass(frozen=True)
class Merchant:
    merchant_id: str
    category: str
    city: int
    latitude: float
    longitude: float
    online: bool


@dataclass
class Card:
    card_id: str
    city: int
    latitude: float
    longitude: float
    spend_scale: float
    daily_rate: float
    peak_hour: float
    category_weights: np.ndarray = field(repr=False)


@dataclass(frozen=True)
class Transaction:
    """One card authorisation.

    ``is_fraud`` and ``fraud_type`` are ground truth for training and evaluation;
    they are never sent to the scoring service (see ``to_event``).
    """

    transaction_id: str
    timestamp: float
    card_id: str
    merchant_id: str
    merchant_category: str
    amount: float
    channel: str
    latitude: float
    longitude: float
    is_fraud: bool = False
    fraud_type: str = ""

    def to_event(self) -> Dict[str, object]:
        """The transaction as it arrives in production: no labels."""
        event = asdict(self)
        del event["is_fraud"], event["fraud_type"]
        return event

    def to_record(self) -> Dict[str, object]:
        """The transaction with its labels, for datasets."""
        return asdict(self)


class Simulator:
    """Generates cards, merchants and a time-ordered transaction stream."""

    def __init__(self, config: Optional[SimulationConfig] = None):
        self.config = config or SimulationConfig()
        self.rng = np.random.default_rng(self.config.seed)
        self.t0 = self.config.start.timestamp()
        self.merchants = self._make_merchants()
        self.cards = self._make_cards()
        self._in_store: Dict[Tuple[int, str], List[Merchant]] = {}
        self._online: Dict[str, List[Merchant]] = {}
        for merchant in self.merchants:
            if merchant.online:
                self._online.setdefault(merchant.category, []).append(merchant)
            else:
                self._in_store.setdefault((merchant.city, merchant.category), []).append(merchant)
        self._all_online = [m for m in self.merchants if m.online]
        self.skimmers = self._make_skimmers()

    # --- entities --------------------------------------------------------------------

    def _jitter(self, city: int, spread: float) -> Tuple[float, float]:
        _, lat, lon = CITIES[city]
        return (round(lat + self.rng.normal(0, spread), 4), round(lon + self.rng.normal(0, spread), 4))

    def _make_merchant(self, index: int, category: str, city: int, online: bool) -> Merchant:
        lat, lon = self._jitter(city, 0.08)
        return Merchant(f"m{index:05d}", category, city, lat, lon, online)

    def _make_merchants(self) -> List[Merchant]:
        merchants: List[Merchant] = []
        # Every city gets an in-store merchant for every in-store category...
        for city in range(len(CITIES)):
            for category in CATEGORIES:
                if category not in ONLINE_CATEGORIES:
                    merchants.append(self._make_merchant(len(merchants) + 1, category, city, False))
        # ...and every category has online merchants.
        for category in CATEGORIES:
            if category in ONLINE_CATEGORIES or category in ("electronics", "travel"):
                for _ in range(4):
                    city = int(self.rng.integers(len(CITIES)))
                    merchants.append(self._make_merchant(len(merchants) + 1, category, city, True))
        weights = np.array([CATEGORY_WEIGHTS[c] for c in CATEGORIES])
        for _ in range(self.config.n_extra_merchants):
            category = CATEGORIES[int(self.rng.choice(len(CATEGORIES), p=weights))]
            online = category in ONLINE_CATEGORIES or (
                category in ("electronics", "travel") and self.rng.random() < 0.4)
            city = int(self.rng.integers(len(CITIES)))
            merchants.append(self._make_merchant(len(merchants) + 1, category, city, online))
        return merchants

    def _make_skimmers(self) -> List[Skimmer]:
        candidates = [m for m in self.merchants if not m.online and m.category in SKIM_CATEGORIES]
        if not candidates or self.config.days < 12:
            return []
        chosen = self.rng.choice(len(candidates), size=min(self.config.n_skimmers, len(candidates)), replace=False)
        skimmers = []
        for index in sorted(int(i) for i in chosen):
            start = self.t0 + float(self.rng.uniform(3, self.config.days - 9)) * DAY
            skimmers.append(Skimmer(candidates[index].merchant_id, start, start + float(self.rng.uniform(4, 9)) * DAY))
        return skimmers

    def _make_cards(self) -> List[Card]:
        base = np.array([CATEGORY_WEIGHTS[c] for c in CATEGORIES])
        cards = []
        for i in range(self.config.n_cards):
            city = int(self.rng.integers(len(CITIES)))
            lat, lon = self._jitter(city, 0.06)
            weights = base * self.rng.lognormal(0, 0.5, len(CATEGORIES))
            cards.append(Card(
                card_id=f"c{i + 1:05d}", city=city, latitude=lat, longitude=lon,
                spend_scale=float(self.rng.lognormal(0, 0.35)),
                daily_rate=float(self.rng.gamma(2.0, 0.9)),
                peak_hour=float(np.clip(self.rng.normal(14, 3), 7, 21)),
                category_weights=weights / weights.sum(),
            ))
        return cards

    # --- helpers ---------------------------------------------------------------------------

    def _other_city(self, city: int) -> int:
        """A city far from ``city`` (at least ~500 km away)."""
        _, lat, lon = CITIES[city]
        far = [i for i, (_, la, lo) in enumerate(CITIES)
               if i != city and haversine_km(lat, lon, la, lo) > 500]
        return int(self.rng.choice(far))

    def _in_store_merchant(self, city: int, category: str) -> Merchant:
        options = self._in_store.get((city, category))
        if not options:  # online-only category: fall back to an online merchant
            return self._online_merchant(category)
        return options[int(self.rng.integers(len(options)))]

    def _online_merchant(self, category: Optional[str] = None) -> Merchant:
        options = self._online.get(category, self._all_online) if category else self._all_online
        return options[int(self.rng.integers(len(options)))]

    def _amount(self, category: str, scale: float, sigma: float = 0.6) -> float:
        median = CATEGORY_MEDIAN_AMOUNT[category] * scale
        return round(max(1.0, float(self.rng.lognormal(math.log(median), sigma))), 2)

    def _txn(self, ts: float, card: Card, merchant: Merchant, amount: float,
             location: Tuple[float, float], fraud_type: str = "") -> Transaction:
        return Transaction(
            transaction_id="", timestamp=round(ts, 1), card_id=card.card_id,
            merchant_id=merchant.merchant_id, merchant_category=merchant.category,
            amount=round(amount, 2), channel="online" if merchant.online else "in_store",
            latitude=location[0], longitude=location[1],
            is_fraud=bool(fraud_type), fraud_type=fraud_type,
        )

    # --- genuine behaviour --------------------------------------------------------------------

    def _trip(self, card: Card) -> Optional[Tuple[float, float, int]]:
        """A genuine trip (start, end, city) for some cards."""
        if self.config.days < 10 or self.rng.random() >= self.config.travel_card_rate:
            return None
        start = self.t0 + float(self.rng.uniform(3, self.config.days - 6)) * DAY
        return start, start + float(self.rng.uniform(2, 6)) * DAY, self._other_city(card.city)

    def _genuine(self, card: Card) -> List[Transaction]:
        trip = self._trip(card)
        txns = []
        for day in range(self.config.days):
            for _ in range(int(self.rng.poisson(card.daily_rate))):
                hour = float(np.clip(self.rng.normal(card.peak_hour, 3.5), 0, 23.99))
                ts = self.t0 + day * DAY + hour * HOUR + float(self.rng.uniform(0, 59)) * MINUTE / 60
                category = CATEGORIES[int(self.rng.choice(len(CATEGORIES), p=card.category_weights))]
                away = trip is not None and trip[0] <= ts <= trip[1]
                city = trip[2] if away else card.city
                online = category in ONLINE_CATEGORIES or (
                    category in ("electronics", "travel") and self.rng.random() < 0.4)
                if online:
                    merchant = self._online_merchant(category)
                    if self.rng.random() < ELSEWHERE_ONLINE_RATE:
                        city = int(self.rng.integers(len(CITIES)))
                    location = self._jitter(city, 0.05)
                else:
                    merchant = self._in_store_merchant(city, category)
                    location = (merchant.latitude, merchant.longitude)
                amount = self._amount(category, card.spend_scale)
                if self.rng.random() < self.config.big_purchase_rate:
                    amount *= float(self.rng.uniform(4, 9))
                txns.append(self._txn(ts, card, merchant, amount, location))
        return txns

    # --- fraud scenarios ----------------------------------------------------------------------

    def _card_testing(self, card: Card, start: float) -> List[Transaction]:
        where = self._jitter(self._other_city(card.city), 0.3)
        ts, txns = start, []
        for _ in range(int(self.rng.integers(3, 8))):
            ts += 30 + float(self.rng.exponential(4 * MINUTE))
            txns.append(self._txn(ts, card, self._online_merchant(), float(self.rng.uniform(0.5, 4.99)),
                                  where, "card_testing"))
        for _ in range(int(self.rng.integers(1, 3))):
            ts += float(self.rng.uniform(10, 60)) * MINUTE
            category = str(self.rng.choice(["electronics", "gift_cards", "online_retail"]))
            txns.append(self._txn(ts, card, self._online_merchant(category),
                                  float(self.rng.uniform(250, 1500)), where, "card_testing"))
        return txns

    def _stolen_card_spree(self, card: Card, start: float) -> List[Transaction]:
        city = self._other_city(card.city)
        ts, txns = start, []
        for _ in range(int(self.rng.integers(3, 11))):
            ts += float(self.rng.uniform(10, 90)) * MINUTE
            category = str(self.rng.choice(["electronics", "jewelry", "gas", "grocery", "entertainment"]))
            merchant = self._in_store_merchant(city, category)
            amount = CATEGORY_MEDIAN_AMOUNT[category] * float(self.rng.uniform(2, 6))
            txns.append(self._txn(ts, card, merchant, amount, (merchant.latitude, merchant.longitude),
                                  "stolen_card_spree"))
        return txns

    def _account_takeover(self, card: Card, start: float) -> List[Transaction]:
        where = self._jitter(self._other_city(card.city), 0.3)
        night = self.t0 + math.floor((start - self.t0) / DAY) * DAY + float(self.rng.uniform(0, 5)) * HOUR
        ts = night if self.rng.random() < 0.6 else start
        txns = []
        for _ in range(int(self.rng.integers(2, 7))):
            ts += float(self.rng.uniform(5, 45)) * MINUTE
            category = str(self.rng.choice(["online_retail", "electronics", "gift_cards"]))
            amount = CATEGORY_MEDIAN_AMOUNT[category] * float(self.rng.uniform(2, 8))
            txns.append(self._txn(ts, card, self._online_merchant(category), amount, where,
                                  "account_takeover"))
        return txns

    def _cloned_card(self, card: Card, start: float, genuine: List[Transaction]) -> List[Transaction]:
        anchors = [t for t in genuine if t.channel == "in_store" and t.timestamp >= start]
        ts = anchors[0].timestamp if anchors else start
        city = self._other_city(card.city)
        txns = []
        for _ in range(int(self.rng.integers(1, 4))):
            ts += float(self.rng.uniform(20, 90)) * MINUTE
            category = str(self.rng.choice(["electronics", "jewelry", "restaurant", "gas"]))
            merchant = self._in_store_merchant(city, category)
            amount = CATEGORY_MEDIAN_AMOUNT[category] * float(self.rng.uniform(1.5, 4))
            txns.append(self._txn(ts, card, merchant, amount, (merchant.latitude, merchant.longitude),
                                  "cloned_card"))
        return txns

    def _local_skimming(self, card: Card, start: float) -> List[Transaction]:
        ts, txns = start, []
        for _ in range(int(self.rng.integers(2, 6))):
            ts += float(self.rng.uniform(2, 20)) * HOUR
            day_start = self.t0 + math.floor((ts - self.t0) / DAY) * DAY
            ts = max(ts, day_start + float(np.clip(self.rng.normal(card.peak_hour, 3), 8, 21)) * HOUR)
            category = str(self.rng.choice(["grocery", "gas", "electronics", "restaurant", "pharmacy"]))
            merchant = self._in_store_merchant(card.city, category)
            amount = CATEGORY_MEDIAN_AMOUNT[category] * card.spend_scale * float(self.rng.uniform(1.0, 2.5))
            txns.append(self._txn(ts, card, merchant, amount, (merchant.latitude, merchant.longitude),
                                  "local_skimming"))
        return txns

    def _fraud(self, card: Card, genuine: List[Transaction]) -> List[Transaction]:
        if self.config.days < 2 or self.rng.random() >= self.config.fraud_card_rate:
            return []
        names = [name for name, _ in FRAUD_SCENARIOS]
        probs = np.array([p for _, p in FRAUD_SCENARIOS])
        scenario = names[int(self.rng.choice(len(names), p=probs / probs.sum()))]
        earliest = min(5.0, self.config.days / 3)          # let cards build some history first
        start = self.t0 + float(self.rng.uniform(earliest, self.config.days - 1)) * DAY
        if scenario == "card_testing":
            return self._card_testing(card, start)
        if scenario == "stolen_card_spree":
            return self._stolen_card_spree(card, start)
        if scenario == "account_takeover":
            return self._account_takeover(card, start)
        return self._cloned_card(card, start, genuine)

    def _skimming_fraud(self, genuine_by_card: Dict[str, List[Transaction]]) -> List[Transaction]:
        """Cards used at a skimmer during its window are later spent locally by fraudsters."""
        cards = {card.card_id: card for card in self.cards}
        windows = {s.merchant_id: s for s in self.skimmers}
        first_visit: Dict[str, float] = {}
        for card_id, txns in genuine_by_card.items():
            for txn in txns:
                skimmer = windows.get(txn.merchant_id)
                if skimmer and skimmer.start <= txn.timestamp <= skimmer.end and card_id not in first_visit:
                    first_visit[card_id] = txn.timestamp
        fraud: List[Transaction] = []
        for card_id in sorted(first_visit):
            if self.rng.random() < self.config.skim_capture_rate:
                start = first_visit[card_id] + float(self.rng.uniform(1, 8)) * DAY
                fraud.extend(self._local_skimming(cards[card_id], start))
        return fraud

    # --- public API ------------------------------------------------------------------------------

    def transactions(self) -> List[Transaction]:
        """Every transaction for every card, in time order, with stable ids."""
        genuine_by_card = {card.card_id: self._genuine(card) for card in self.cards}
        txns: List[Transaction] = [t for card_txns in genuine_by_card.values() for t in card_txns]
        for card in self.cards:
            txns.extend(self._fraud(card, genuine_by_card[card.card_id]))
        txns.extend(self._skimming_fraud(genuine_by_card))
        end = self.t0 + self.config.days * DAY
        txns = [t for t in txns if t.timestamp < end]
        txns.sort(key=lambda t: (t.timestamp, t.card_id))
        return [Transaction(**{**t.to_record(), "transaction_id": f"t{i:08d}"}) for i, t in enumerate(txns, 1)]

    def stream(self) -> Iterator[Transaction]:
        """The same transactions, one at a time."""
        yield from self.transactions()

    def fraud_reports(self, transactions: List[Transaction]) -> List[FraudReport]:
        """When each fraud episode becomes known, in report order.

        One report per (card, fraud type), arriving ``report_delay_days`` after the
        episode's first fraudulent transaction. Reports after the end of the
        simulation are dropped (they haven't arrived yet).

        Args:
            transactions: Output of ``transactions()``.

        Returns:
            list[FraudReport]: Reports sorted by ``reported_at``.
        """
        rng = np.random.default_rng(self.config.seed + 1)  # separate stream: labels don't shift the data
        low, high = self.config.report_delay_days
        end = self.t0 + self.config.days * DAY
        first: Dict[Tuple[str, str], Transaction] = {}
        for txn in transactions:
            if txn.is_fraud:
                first.setdefault((txn.card_id, txn.fraud_type), txn)
        reports = []
        for (card_id, fraud_type), txn in sorted(first.items(), key=lambda item: item[1].timestamp):
            reported_at = txn.timestamp + float(rng.uniform(low, high)) * DAY
            if reported_at < end:
                reports.append(FraudReport(card_id, txn.transaction_id, txn.timestamp, round(reported_at, 1),
                                           FRAUD_CATEGORY[fraud_type]))
        return sorted(reports, key=lambda r: r.reported_at)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two points, in kilometres."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(a)))
