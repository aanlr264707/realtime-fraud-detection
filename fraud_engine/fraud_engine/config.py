"""Constants shared by the simulator, the feature engine and the model."""

from __future__ import annotations

from typing import Dict, Optional, Tuple

CATEGORIES: Tuple[str, ...] = (
    "grocery", "gas", "restaurant", "online_retail", "electronics",
    "travel", "entertainment", "pharmacy", "jewelry", "gift_cards",
)

# Median ticket size per category, in dollars (amounts are log-normal around these).
CATEGORY_MEDIAN_AMOUNT: Dict[str, float] = {
    "grocery": 55, "gas": 45, "restaurant": 38, "online_retail": 70, "electronics": 220,
    "travel": 380, "entertainment": 45, "pharmacy": 28, "jewelry": 400, "gift_cards": 75,
}

# How often a typical cardholder shops in each category.
CATEGORY_WEIGHTS: Dict[str, float] = {
    "grocery": 0.24, "gas": 0.14, "restaurant": 0.22, "online_retail": 0.16, "electronics": 0.03,
    "travel": 0.02, "entertainment": 0.09, "pharmacy": 0.07, "jewelry": 0.01, "gift_cards": 0.02,
}

ONLINE_CATEGORIES = frozenset({"online_retail", "gift_cards"})

# (name, latitude, longitude)
CITIES: Tuple[Tuple[str, float, float], ...] = (
    ("New York", 40.71, -74.01), ("Los Angeles", 34.05, -118.24), ("Chicago", 41.88, -87.63),
    ("Houston", 29.76, -95.37), ("Phoenix", 33.45, -112.07), ("Philadelphia", 39.95, -75.17),
    ("San Antonio", 29.42, -98.49), ("San Diego", 32.72, -117.16), ("Dallas", 32.78, -96.80),
    ("Austin", 30.27, -97.74), ("Jacksonville", 30.33, -81.66), ("Columbus", 39.96, -83.00),
    ("Charlotte", 35.23, -80.84), ("Indianapolis", 39.77, -86.16), ("Seattle", 47.61, -122.33),
    ("Denver", 39.74, -104.99), ("Boston", 42.36, -71.06), ("Nashville", 36.16, -86.78),
    ("Detroit", 42.33, -83.05), ("Portland", 45.52, -122.68), ("Las Vegas", 36.17, -115.14),
    ("Atlanta", 33.75, -84.39), ("Miami", 25.76, -80.19), ("Minneapolis", 44.98, -93.27),
    ("Raleigh", 35.78, -78.64),
)

SMALL_AMOUNT = 5.0  # "card testing" probes are usually under $5

# Numeric model inputs, in the order the network expects them.
NUMERIC_FEATURES: Tuple[str, ...] = (
    "log_amount",
    "amount_zscore",
    "hour_sin",
    "hour_cos",
    "is_online",
    "txn_count_1h",
    "txn_count_24h",
    "log_amount_sum_24h",
    "small_txn_count_1h",
    "log_seconds_since_last",
    "log_distance_from_home_km",
    "log_speed_from_last_kmh",
    "is_new_merchant",
    "is_new_category",
    "log_card_history",
)
CATEGORY_FEATURE = "merchant_category"

# Plain-language reason codes, one per direction: (when the value is above the
# training average, when it is below). Reason codes are only shown for features
# that push the score up, and the wording has to match the direction: a $2 charge
# can raise the score (card testing), but it is not a "large amount". None means
# that direction is never a sensible reason to give an analyst.
FEATURE_REASONS: Dict[str, Tuple[Optional[str], Optional[str]]] = {
    "log_amount": ("Large amount", "Very small amount, typical of card testing"),
    "amount_zscore": ("Amount far above this card's usual spending", "Much smaller than this card's usual purchases"),
    "hour_sin": ("Unusual time of day", "Unusual time of day"),
    "hour_cos": ("Unusual time of day", "Unusual time of day"),
    "is_online": ("Card-not-present (online) purchase", None),
    "txn_count_1h": ("Many transactions in the past hour", None),
    "txn_count_24h": ("Many transactions in the past day", None),
    "log_amount_sum_24h": ("High total spend in the past day", None),
    "small_txn_count_1h": ("Several tiny purchases in the past hour (card testing)", None),
    "log_seconds_since_last": ("Long gap since the previous transaction", "Very soon after the previous transaction"),
    "log_distance_from_home_km": ("Far from this card's usual location", None),
    "log_speed_from_last_kmh": ("Impossible travel speed since the previous transaction", None),
    "is_new_merchant": ("First purchase at this merchant", None),
    "is_new_category": ("First purchase in this category", None),
    "log_card_history": (None, "Little history for this card"),
}

SECONDS_PER_DAY = 86_400
