"""Compare a candidate Linux image with the published Glossleaf 1.0.0 image."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

from e2e_chaptarr import _counts, _post
from e2e_docker import chaptarr_url
from e2e_install import ROOT, saved_profiles

PASSWORD = "fixture-only-password"
CHAPTER = "{http://www.w3.org/1999/xhtml}body"
USER = f"{os.getuid()}:{os.getgid()}"


def docker(*args: str) -> str:
    return subprocess.check_output(["docker", *args], text=True, timeout=120).strip()


def snapshot(path: Path) -> tuple[str, int]:
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


def validate(image: str, output: Path) -> None:
    docker(
        "run",
        "--rm",
        "--network",
        "none",
        "--user",
        USER,
        "--mount",
        f"type=bind,source={output.parent},target=/output,readonly",
        image,
        "epubcheck",
        f"/output/{output.name}",
    )


def normalized_conversion(
    image: str, source: Path, output: Path, profile: Path
) -> tuple[dict[str, object], str]:
    report = json.loads(
        docker(
            "run",
            "--rm",
            "--network",
            "none",
            "--user",
            USER,
            "--mount",
            f"type=bind,source={source.parent},target=/input,readonly",
            "--mount",
            f"type=bind,source={output.parent},target=/output",
            image,
            "glossleaf",
            "annotate",
            f"/input/{source.name}",
            "--profile",
            f"/input/{profile.name}",
            "--output",
            f"/output/{output.name}",
            "--json",
        )
    )
    assert report["status"] == "completed", report
    assert report["validator"] == "passed" and report["hints"] > 0, report
    validate(image, output)
    del report["engine_version"], report["output"]
    with ZipFile(output) as book:
        chapter = ElementTree.fromstring(book.read("control.xhtml")).find(CHAPTER)
        assert chapter is not None, output
        return report, ElementTree.tostring(chapter, encoding="unicode")


def compare_profiles(previous: str, candidate: str, root: Path, fixture: Path) -> None:
    inputs, old, new = (root / name for name in ("profile-input", "prior", "candidate"))
    for directory in (inputs, old, new):
        directory.mkdir()
    source = inputs / fixture.name
    shutil.copyfile(fixture, source)
    source_before = snapshot(source)
    for schema, path in enumerate(saved_profiles(inputs), start=1):
        profile = inputs / path.name
        if path != profile:
            shutil.copyfile(path, profile)
        profile_before = snapshot(profile)
        destination = f"{profile.stem}.epub"
        baseline = normalized_conversion(previous, source, old / destination, profile)
        result = normalized_conversion(candidate, source, new / destination, profile)
        assert result == baseline, (schema, baseline, result)
        assert result[0]["profile_version"] == schema, result[0]
        assert snapshot(source) == source_before, source
        assert snapshot(profile) == profile_before, profile
        print(
            f"Schema {schema} matched and passed EPUBCheck on both images: {result[0]}"
        )


@contextmanager
def receiver(image: str, inputs: Path, outputs: Path) -> Iterator[str]:
    container = docker(
        "run",
        "--rm",
        "--detach",
        "--user",
        USER,
        "--publish",
        "127.0.0.1::8766",
        "--mount",
        f"type=bind,source={inputs},target=/books,readonly",
        "--mount",
        f"type=bind,source={outputs},target=/annotated",
        "--env",
        f"GLOSSLEAF_CHAPTARR_PASSWORD={PASSWORD}",
        "--env",
        "GLOSSLEAF_CHAPTARR_INPUT_ROOT=/books",
        "--env",
        "GLOSSLEAF_CHAPTARR_OUTPUT_ROOT=/annotated",
        "--env",
        "GLOSSLEAF_CHAPTARR_PATH_PREFIX=/ebooks",
        image,
        "glossleaf-chaptarr",
        "--container",
        "--bind",
        "0.0.0.0",
        "--port",
        "8766",
    )
    try:
        url = chaptarr_url(container)
        assert _post(url, PASSWORD, {"eventType": "Test"}) == (200, {"status": "ok"})
        yield url
    finally:
        docker("stop", "--time", "5", container)


def import_event(name: str) -> dict[str, object]:
    return {
        "eventType": "Download",
        "isUpgrade": False,
        "bookFiles": [{"path": f"/ebooks/{name}"}],
    }


def compare_receivers(previous: str, candidate: str, root: Path, fixture: Path) -> None:
    inputs, outputs = root / "library", root / "annotated"
    inputs.mkdir()
    outputs.mkdir()
    source, copy = inputs / "original.epub", outputs / "original.epub"
    new_source, new_copy = inputs / "new.epub", outputs / "new.epub"
    shutil.copyfile(fixture, source)
    shutil.copyfile(fixture, new_source)
    original_before = snapshot(source)
    new_before = snapshot(new_source)
    original_event = import_event(source.name)
    with receiver(previous, inputs, outputs) as url:
        status, report = _post(url, PASSWORD, original_event)
        assert status == 200, report
        _counts(report, completed=1, skipped=0, ignored=0, failed=0)
        assert snapshot(source) == original_before, source
        validate(previous, copy)
        previous_copy = snapshot(copy)

    with receiver(candidate, inputs, outputs) as url:
        status, report = _post(url, PASSWORD, original_event)
        assert status == 200, report
        _counts(report, completed=0, skipped=1, ignored=0, failed=0)
        assert snapshot(source) == original_before, source
        assert snapshot(copy) == previous_copy, copy
        status, report = _post(url, PASSWORD, import_event(new_source.name))
        assert status == 200, report
        _counts(report, completed=1, skipped=0, ignored=0, failed=0)
        validate(candidate, new_copy)
        assert snapshot(source) == original_before, source
        assert snapshot(copy) == previous_copy, copy
        assert snapshot(new_source) == new_before, new_source
    print("Replay preserved the original and annotated EPUBs (SHA-256 and mtime).")
    print("Candidate imported a new EPUB, preserved its source, and passed EPUBCheck.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "previous", help="local reference to the published platform digest"
    )
    parser.add_argument(
        "candidate", help="local reference to the candidate platform digest"
    )
    parser.add_argument("--candidate-version", required=True)
    parser.add_argument(
        "--platform", required=True, choices=("linux/amd64", "linux/arm64")
    )
    args = parser.parse_args()
    for image, expected in (
        (args.previous, "1.0.0"),
        (args.candidate, args.candidate_version),
    ):
        if not re.fullmatch(r"[^@\s]+@sha256:[0-9a-f]{64}", image):
            parser.error(f"an immutable image reference is required: {image}")
        platform = docker(
            "image", "inspect", "--format", "{{.Os}}/{{.Architecture}}", image
        )
        assert platform == args.platform, (image, platform, args.platform)
        version = docker(
            "run", "--rm", "--network", "none", image, "glossleaf", "--version"
        )
        assert version == expected, (image, version, expected)
        print(f"Confirmed Glossleaf {version}, {platform}: {image}", flush=True)
    with tempfile.TemporaryDirectory(prefix="glossleaf-release-compat-") as temporary:
        root = Path(temporary).resolve()
        fixture = root / "fixture.epub"
        subprocess.run(
            [
                sys.executable,
                str(ROOT / "tests/fixtures/rendering/build_fixture.py"),
                "--plain",
                "--output",
                fixture,
            ],
            check=True,
        )
        compare_profiles(args.previous, args.candidate, root, fixture)
        compare_receivers(args.previous, args.candidate, root, fixture)


if __name__ == "__main__":
    main()
