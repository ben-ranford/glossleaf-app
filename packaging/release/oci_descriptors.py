"""Validate a staged OCI index and write its immutable descriptors."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--index-digest", required=True)
    parser.add_argument("--amd64", required=True)
    parser.add_argument("--arm64", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    expected = {"amd64": args.amd64, "arm64": args.arm64}
    if not all(
        DIGEST.fullmatch(value) for value in [args.index_digest, *expected.values()]
    ):
        raise SystemExit("OCI digests must be lowercase sha256 digests")
    index = json.loads(args.index.read_text())
    manifests = index.get("manifests")
    if not isinstance(manifests, list):
        raise SystemExit("Expected an OCI image index")
    found = {
        item.get("platform", {}).get("architecture"): item.get("digest")
        for item in manifests
        if item.get("platform", {}).get("os") == "linux"
    }
    if found != expected:
        raise SystemExit(
            "OCI index platform descriptors did not match staged manifests"
        )
    attestations = [
        item
        for item in manifests
        if item.get("platform", {}).get("os") == "unknown"
        and item.get("platform", {}).get("architecture") == "unknown"
    ]
    references = {
        item.get("annotations", {}).get("vnd.docker.reference.digest")
        for item in attestations
    }
    if not all(digest in references for digest in expected.values()):
        raise SystemExit("Each runnable OCI descriptor requires an attestation")
    args.output.write_text(
        json.dumps(
            {
                "name": args.image,
                "index_digest": args.index_digest,
                "platform_digests": {
                    f"linux/{arch}": digest for arch, digest in expected.items()
                },
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
