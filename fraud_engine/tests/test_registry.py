import json

import boto3
import numpy as np
import pytest
from moto import mock_aws

from fraud_engine.registry import S3Registry, load_bundle
from fraud_engine.train import predict


@pytest.fixture()
def s3():
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket="fraud-models")
        yield client


def test_push_and_pull_round_trip(s3, bundle_dir, splits, tmp_path):
    registry = S3Registry("fraud-models", client=s3)
    assert registry.push(bundle_dir) == "fraudnet-test"
    assert registry.latest_version() == "fraudnet-test"
    keys = {o["Key"] for o in s3.list_objects_v2(Bucket="fraud-models")["Contents"]}
    assert keys == {"models/latest.json", "models/fraudnet-test/model.pt", "models/fraudnet-test/metadata.json"}

    pulled, _ = load_bundle(str(registry.pull(str(tmp_path / "pulled"))))
    original, _ = load_bundle(bundle_dir)
    sample = splits[1].head(200)
    assert np.allclose(predict(pulled, sample), predict(original, sample))


def test_missing_bundle_file_is_a_clear_error(tmp_path):
    (tmp_path / "metadata.json").write_text(json.dumps({"version": "x", "threshold": 0.5}))
    with pytest.raises(FileNotFoundError, match="model.pt"):
        load_bundle(str(tmp_path))
