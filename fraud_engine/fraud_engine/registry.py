"""Save and load model bundles, locally or in Amazon S3.

A bundle is a folder with two files:

* ``model.pt``       network weights, including the input normalisation
* ``metadata.json``  architecture, version, threshold, feature order, vocabulary, metrics

Weights are loaded with ``torch.load(weights_only=True)``, which refuses to run
arbitrary pickled code, so a tampered model file can't execute anything.

``S3Registry`` stores bundles as ``s3://<bucket>/<prefix>/<version>/...`` plus a
``latest.json`` pointer, so a scoring service can pull the newest model at startup.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import torch

from .model import build_model

BUNDLE_FILES = ("model.pt", "metadata.json")


def save_bundle(model: torch.nn.Module, metadata: Dict[str, Any], directory: str) -> Path:
    """Write the model's weights and metadata (including its architecture).

    Args:
        model: Trained network in eval mode.
        metadata: JSON-serialisable description (must include ``version`` and ``threshold``).
        directory: Destination folder (created if needed).

    Preconditions:
        ``metadata`` has ``version`` and ``threshold``.

    Returns:
        pathlib.Path: The bundle folder.
    """
    assert "version" in metadata and "threshold" in metadata, "save_bundle: version and threshold required"
    path = Path(directory)
    path.mkdir(parents=True, exist_ok=True)
    torch.save(model.state_dict(), path / "model.pt")
    full = {**metadata, "architecture": model.architecture}
    (path / "metadata.json").write_text(json.dumps(full, indent=2) + "\n")
    return path


def load_bundle(directory: str) -> Tuple[torch.nn.Module, Dict[str, Any]]:
    """Load a bundle written by ``save_bundle``.

    Args:
        directory: Bundle folder.

    Returns:
        tuple: ``(model in eval mode, metadata)``.

    Raises:
        FileNotFoundError: If a bundle file is missing.
    """
    path = Path(directory)
    for name in BUNDLE_FILES:
        if not (path / name).is_file():
            raise FileNotFoundError(f"model bundle is missing {path / name}")
    metadata = json.loads((path / "metadata.json").read_text())
    model = build_model(metadata["architecture"])
    model.load_state_dict(torch.load(path / "model.pt", map_location="cpu", weights_only=True))
    return model.eval(), metadata


class S3Registry:
    """Model bundles in an S3 bucket.

    Args:
        bucket: Bucket name.
        prefix: Key prefix for all bundles.
        client: A boto3 S3 client (created from the environment if omitted).
    """

    def __init__(self, bucket: str, prefix: str = "models", client: Optional[Any] = None):
        if client is None:
            import boto3
            client = boto3.client("s3")
        self.bucket, self.prefix, self.client = bucket, prefix.strip("/"), client

    def _key(self, *parts: str) -> str:
        return "/".join([self.prefix, *parts])

    def push(self, directory: str) -> str:
        """Upload a bundle and make it the latest version.

        Args:
            directory: Bundle folder.

        Returns:
            str: The version that was uploaded.
        """
        metadata = json.loads((Path(directory) / "metadata.json").read_text())
        version = str(metadata["version"])
        for name in BUNDLE_FILES:
            self.client.upload_file(str(Path(directory) / name), self.bucket, self._key(version, name))
        self.client.put_object(Bucket=self.bucket, Key=self._key("latest.json"),
                               Body=json.dumps({"version": version}).encode())
        return version

    def latest_version(self) -> str:
        """Return the version ``latest.json`` points to."""
        body = self.client.get_object(Bucket=self.bucket, Key=self._key("latest.json"))["Body"].read()
        return str(json.loads(body)["version"])

    def pull(self, destination: str, version: Optional[str] = None) -> Path:
        """Download a bundle.

        Args:
            destination: Local folder to write into.
            version: Version to fetch (default: latest).

        Returns:
            pathlib.Path: The local bundle folder.
        """
        version = version or self.latest_version()
        path = Path(destination)
        path.mkdir(parents=True, exist_ok=True)
        for name in BUNDLE_FILES:
            self.client.download_file(self.bucket, self._key(version, name), str(path / name))
        return path


def main() -> None:
    """Command line: ``push`` a bundle to S3 or ``pull`` one from it."""
    parser = argparse.ArgumentParser(description="Move model bundles to and from S3.")
    parser.add_argument("action", choices=("push", "pull"))
    parser.add_argument("--bucket", default=os.environ.get("MODEL_BUCKET"), required="MODEL_BUCKET" not in os.environ)
    parser.add_argument("--dir", default="models/fraudnet")
    parser.add_argument("--version", default=None)
    args = parser.parse_args()
    registry = S3Registry(args.bucket)
    if args.action == "push":
        print("Uploaded version", registry.push(args.dir))
    else:
        print("Downloaded to", registry.pull(args.dir, args.version))


if __name__ == "__main__":
    main()
