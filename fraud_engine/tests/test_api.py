import pytest
from fastapi.testclient import TestClient

from fraud_engine.api import MAX_BATCH, create_app
from fraud_engine.scoring import Scorer


@pytest.fixture()
def client(bundle_dir):
    return TestClient(create_app(Scorer.from_directory(bundle_dir)))


def test_health_and_model(client):
    assert client.get("/health").json()["status"] == "ok"
    info = client.get("/v1/model").json()
    assert info["version"] == "fraudnet-test" and 0 < info["threshold"] < 1


def test_score_one_and_a_batch(client, transactions):
    one = client.post("/v1/score", json=transactions[0].to_event())
    assert one.status_code == 200 and one.json()["transaction_id"] == transactions[0].transaction_id
    batch = client.post("/v1/score/batch", json=[t.to_event() for t in transactions[1:51]])
    assert batch.status_code == 200 and len(batch.json()) == 50
    assert client.get("/health").json()["cards_tracked"] > 0


@pytest.mark.parametrize("change", [{"amount": -1}, {"channel": "fax"}, {"latitude": 123}, {"card_id": ""}])
def test_invalid_transactions_are_422(client, transactions, change):
    assert client.post("/v1/score", json={**transactions[0].to_event(), **change}).status_code == 422


def test_batch_size_is_limited(client, transactions):
    too_many = [transactions[0].to_event()] * (MAX_BATCH + 1)
    assert client.post("/v1/score/batch", json=too_many).status_code == 413
