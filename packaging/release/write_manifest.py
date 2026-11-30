"""Write a checksum-bound release manifest from accepted release artifacts."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

SHA256 = re.compile(r"^sha256:[0-9a-f]{64}$")
SOURCE_SHA = re.compile(r"^[0-9a-f]{40}$")
VERSION = re.compile(r"^v?[0-9]+\.[0-9]+\.[0-9]+(?:[.-][0-9A-Za-z.-]+)?$")


def checksum(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def existing_file(value: str) -> Path:
    path = Path(value)
    if not path.is_file() or path.is_symlink():
        raise argparse.ArgumentTypeError(f"Expected a regular file: {path}")
    return path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument(
        "--desktop-artifact", type=existing_file, action="append", default=[]
    )
    parser.add_argument("--wheel", type=existing_file, required=True)
    parser.add_argument("--source-archive", type=existing_file, required=True)
    parser.add_argument(
        "--companion-archive", type=existing_file, action="append", default=[]
    )
    parser.add_argument("--image-name")
    parser.add_argument("--image-amd64-digest")
    parser.add_argument("--image-arm64-digest")
    parser.add_argument("--oci-descriptors", type=existing_file)
    parser.add_argument("--desktop-java-version")
    parser.add_argument("--desktop-java-source-url")
    parser.add_argument("--formula-source-url")
    parser.add_argument("--formula-source-sha256")
    parser.add_argument("--output", type=Path, required=True)
    return parser.parse_args()


def release_file(path: Path) -> dict[str, object]:
    return {"name": path.name, "sha256": checksum(path), "size": path.stat().st_size}


def main() -> None:
    args = parse_args()
    if SOURCE_SHA.fullmatch(args.source_sha) is None:
        raise SystemExit("--source-sha must be a lowercase full commit SHA")
    if VERSION.fullmatch(args.version) is None:
        raise SystemExit("--version must be a semantic version")
    image_values = (args.image_name, args.image_amd64_digest, args.image_arm64_digest)
    if args.oci_descriptors and any(image_values):
        raise SystemExit("Use OCI descriptors or legacy image fields, not both")
    if any(image_values) and not all(image_values):
        raise SystemExit("Provide all image fields or none of them")
    if args.image_name and (
        SHA256.fullmatch(args.image_amd64_digest) is None
        or SHA256.fullmatch(args.image_arm64_digest) is None
    ):
        raise SystemExit("Image digests must be lowercase sha256 digests")
    formula_values = (args.formula_source_url, args.formula_source_sha256)
    if any(formula_values) and not all(formula_values):
        raise SystemExit("Provide both formula source fields or neither")
    if (
        args.formula_source_sha256
        and re.fullmatch(r"[0-9a-f]{64}", args.formula_source_sha256) is None
    ):
        raise SystemExit("Formula source SHA-256 must be lowercase hexadecimal")

    artifact_paths = [
        args.wheel,
        args.source_archive,
        *args.desktop_artifact,
        *args.companion_archive,
    ]
    names = [path.name for path in artifact_paths]
    if len(names) != len(set(names)):
        raise SystemExit("Release artifact names must be unique")
    manifest: dict[str, object] = {
        "version": args.version.removeprefix("v"),
        "source_sha": args.source_sha,
        "artifacts": sorted(
            (release_file(path) for path in artifact_paths),
            key=lambda item: str(item["name"]),
        ),
    }
    if args.oci_descriptors:
        image = json.loads(args.oci_descriptors.read_text())
        digests = image.get("platform_digests", {})
        if (
            not isinstance(image.get("name"), str)
            or not SHA256.fullmatch(image.get("index_digest", ""))
            or any(
                not SHA256.fullmatch(digests.get(platform, ""))
                for platform in ("linux/amd64", "linux/arm64")
            )
        ):
            raise SystemExit("Invalid OCI descriptor evidence")
        manifest["image"] = {"candidate": image}
    elif args.image_name:
        manifest["image"] = {
            "name": args.image_name,
            "platform_digests": {
                "linux/amd64": args.image_amd64_digest,
                "linux/arm64": args.image_arm64_digest,
            },
        }
    if args.formula_source_url:
        manifest["homebrew"] = {
            "source_url": args.formula_source_url,
            "source_sha256": args.formula_source_sha256,
        }
    if args.desktop_java_version or args.desktop_java_source_url:
        if not (args.desktop_java_version and args.desktop_java_source_url):
            raise SystemExit("Provide both desktop Java evidence fields")
        manifest["desktop_java"] = {
            "vendor": "Eclipse Adoptium Temurin",
            "version": args.desktop_java_version,
            "source_url": args.desktop_java_source_url,
        }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
