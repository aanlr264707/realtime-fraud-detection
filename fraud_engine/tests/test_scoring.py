from fraud_engine.config import FEATURE_REASONS
from fraud_engine.scoring import MAX_REASONS, Scorer
from tests.test_features import txn


def test_scores_are_probabilities_and_alerts_explain_themselves(bundle_dir, transactions):
    scorer = Scorer.from_directory(bundle_dir)
    results = [scorer.score(t.to_event()) for t in transactions[:5000]]
    assert all(0.0 <= r.fraud_probability <= 1.0 for r in results)
    alerts = [r for r in results if r.is_alert]
    assert alerts, "expected some alerts in a fraud-heavy sample"
    for result in alerts:
        assert 1 <= len(result.reasons) <= MAX_REASONS
        assert len({r.description for r in result.reasons}) == len(result.reasons)
        assert all(r.contribution > 0 for r in result.reasons)
    assert all(not r.reasons for r in results if not r.is_alert)
    assert len(scorer.store) > 0


def test_card_testing_burst_scores_higher_than_normal_spend(bundle_dir):
    scorer = Scorer.from_directory(bundle_dir)
    for day in range(10):
        scorer.score(txn(day * 1440 + 600, amount=45, merchant=f"m{day % 3}"))
    normal = scorer.score(txn(10 * 1440 + 600, amount=48, merchant="m1"))
    for i in range(4):
        scorer.score(txn(10 * 1440 + 900 + i, amount=1.99, merchant=f"web{i}", category="online_retail",
                         channel="online", lat=25.76, lon=-80.19))
    cash_out = scorer.score(txn(10 * 1440 + 930, amount=1200, merchant="web9", category="electronics",
                                channel="online", lat=25.76, lon=-80.19))
    assert cash_out.fraud_probability > normal.fraud_probability
    assert cash_out.is_alert


def test_reason_wording_matches_the_direction_of_the_value(bundle_dir):
    scorer = Scorer.from_directory(bundle_dir)
    for day in range(10):
        scorer.score(txn(day * 1440 + 600, amount=60, merchant=f"m{day % 3}"))
    tiny = [scorer.score(txn(10 * 1440 + 900 + i, amount=0.99, merchant=f"web{i}", category="online_retail",
                             channel="online", lat=25.76, lon=-80.19)) for i in range(5)]
    amount_reasons = [r for result in tiny for r in result.reasons if r.feature in ("log_amount", "amount_zscore")]
    assert amount_reasons, "expected the tiny amounts themselves to be one of the reasons"
    # Below-average amounts must use the below-average wording, never "large".
    assert all(r.description == FEATURE_REASONS[r.feature][1] for r in amount_reasons)
