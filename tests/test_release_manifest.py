"""Tests for the checksum-bound release manifest writer."""

from __future__ import annotations

import json
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).parents[1]
WRITER = ROOT / "packaging/release/write_manifest.py"
OCI = ROOT / "packaging/release/oci_descriptors.py"


def test_manifest_binds_exact_files_and_platform_digests(tmp_path: Path) -> None:
    wheel = tmp_path / "glossleaf-0.2.0-py3-none-any.whl"
    source = tmp_path / "glossleaf-0.2.0.tar.gz"
    desktop = tmp_path / "glossleaf-0.2.0-linux-amd64.tar.gz"
    for path, contents in (
        (wheel, b"wheel"),
        (source, b"source"),
        (desktop, b"desktop"),
    ):
        path.write_bytes(contents)
    output = tmp_path / "release-manifest.json"

    subprocess.run(
        [
            sys.executable,
            WRITER,
            "--source-sha",
            "a" * 40,
            "--version",
            "0.2.0",
            "--wheel",
            wheel,
            "--source-archive",
            source,
            "--desktop-artifact",
            desktop,
            "--image-name",
            "ghcr.io/ben-ranford/glossleaf",
            "--image-amd64-digest",
            "sha256:" + "b" * 64,
            "--image-arm64-digest",
            "sha256:" + "c" * 64,
            "--output",
            output,
        ],
        check=True,
    )

    manifest = json.loads(output.read_text())
    assert manifest["source_sha"] == "a" * 40
    assert manifest["image"]["platform_digests"]["linux/amd64"] == "sha256:" + "b" * 64
    assert manifest["artifacts"] == [
        {
            "name": path.name,
            "sha256": sha256(contents).hexdigest(),
            "size": len(contents),
        }
        for path, contents in sorted(
            ((wheel, b"wheel"), (source, b"source"), (desktop, b"desktop")),
            key=lambda item: item[0].name,
        )
    ]


def test_manifest_rejects_incomplete_image_metadata(tmp_path: Path) -> None:
    wheel = tmp_path / "glossleaf.whl"
    source = tmp_path / "glossleaf.tar.gz"
    wheel.write_bytes(b"wheel")
    source.write_bytes(b"source")

    result = subprocess.run(
        [
            sys.executable,
            WRITER,
            "--source-sha",
            "a" * 40,
            "--version",
            "0.2.0",
            "--wheel",
            wheel,
            "--source-archive",
            source,
            "--image-name",
            "ghcr.io/ben-ranford/glossleaf",
            "--output",
            tmp_path / "manifest.json",
        ],
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert "Provide all image fields" in result.stderr


def test_oci_descriptor_writer_requires_the_runnable_child_digests(
    tmp_path: Path,
) -> None:
    index = tmp_path / "index.json"
    index.write_text(
        json.dumps(
            {
                "manifests": [
                    {
                        "digest": "sha256:" + "b" * 64,
                        "platform": {"os": "linux", "architecture": "amd64"},
                    },
                    {
                        "digest": "sha256:" + "c" * 64,
                        "platform": {"os": "linux", "architecture": "arm64"},
                    },
                    {
                        "digest": "sha256:" + "d" * 64,
                        "platform": {"os": "unknown", "architecture": "unknown"},
                        "annotations": {
                            "vnd.docker.reference.digest": "sha256:" + "b" * 64
                        },
                    },
                    {
                        "digest": "sha256:" + "e" * 64,
                        "platform": {"os": "unknown", "architecture": "unknown"},
                        "annotations": {
                            "vnd.docker.reference.digest": "sha256:" + "c" * 64
                        },
                    },
                ]
            }
        )
    )
    output = tmp_path / "oci.json"
    subprocess.run(
        [
            sys.executable,
            OCI,
            "--index",
            index,
            "--image",
            "ghcr.io/example/candidate",
            "--index-digest",
            "sha256:" + "a" * 64,
            "--amd64",
            "sha256:" + "b" * 64,
            "--arm64",
            "sha256:" + "c" * 64,
            "--output",
            output,
        ],
        check=True,
    )
    assert (
        json.loads(output.read_text())["platform_digests"]["linux/arm64"]
        == "sha256:" + "c" * 64
    )
