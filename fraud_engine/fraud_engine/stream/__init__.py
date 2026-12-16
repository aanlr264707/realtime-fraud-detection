"""Streaming: Kafka in and out, MongoDB storage, the scoring worker and the skimmer detector."""

TRANSACTIONS_TOPIC = "transactions"
SCORED_TOPIC = "transactions.scored"
ALERTS_TOPIC = "fraud.alerts"
DEAD_LETTER_TOPIC = "transactions.dlq"
FEEDBACK_TOPIC = "fraud.feedback"            # confirmed fraud: analysts (alerts API) and chargebacks
COMPROMISED_TOPIC = "merchant.compromised"   # suspected skimmers found by the compromise detector
