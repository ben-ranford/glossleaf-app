"""Exercise a portable archive without a source checkout."""

from __future__ import annotations

import argparse
import json
import os
import queue
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import zipfile
from hashlib import sha256
from pathlib import Path
from typing import TextIO
from urllib.request import Request, urlopen

ROOT = Path(__file__).parents[2]


def _executable(root: Path, component: str, name: str) -> Path:
    suffix = ".exe" if os.name == "nt" else ""
    executable = next(root.glob(f"*/{component}/{name}{suffix}"), None)
    if executable is None or not executable.is_file():
        raise RuntimeError(f"Expected {component}/{name}{suffix} in portable archive.")
    return executable


def _read_line(stream: TextIO, output: queue.Queue[str]) -> None:
    output.put(stream.readline())


def _extract(archive: Path, destination: Path) -> None:
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as source:
            source.extractall(destination)
        return
    with tarfile.open(archive, "r:gz") as source:
        source.extractall(destination, filter="data")


def _isolated_environment(root: Path) -> dict[str, str]:
    """Ensure a bundle uses its own validator instead of a host executable."""
    environment = os.environ.copy()
    empty_path = root / "empty-path"
    empty_path.mkdir()
    environment["PATH"] = str(empty_path)
    return environment


def _fixture(root: Path) -> Path:
    source = root / "source book.epub"
    generator = ROOT / "tests/fixtures/rendering/build_fixture.py"
    subprocess.run(
        [sys.executable, str(generator), "--plain", "--output", str(source)],
        check=True,
    )
    return source


def _smoke_browser(
    url: str,
    source: Path,
    cli: Path,
    root: Path,
    environment: dict[str, str],
) -> None:
    downloads = root / "downloads"
    subprocess.run(
        [
            "node",
            ROOT / "scripts/e2e_browser.mjs",
            url,
            source,
            downloads,
            "chromium",
            "--sample-only",
        ],
        check=True,
        cwd=root,
        timeout=120,
    )
    resources = cli.parent.parent / "resources"
    java = "java.exe" if os.name == "nt" else "java"
    for name in ("sample-keyboard-mobile.epub", "sample-keyboard-wide.epub"):
        subprocess.run(
            [
                resources / "jre" / "bin" / java,
                "-jar",
                resources / "epubcheck" / "epubcheck.jar",
                downloads / name,
            ],
            check=True,
            cwd=root,
            env=environment,
            timeout=60,
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    prefix = "glossleaf browser smoke " if args.browser else "glossleaf-smoke-"
    with tempfile.TemporaryDirectory(prefix=prefix) as temporary:
        root = Path(temporary)
        _extract(args.archive, root)
        cli = _executable(root, "cli", "glossleaf")
        app = _executable(root, "browser", "glossleaf-browser")
        environment = _isolated_environment(root)
        source = _fixture(root)
        source_sha = sha256(source.read_bytes()).digest()
        annotated = root / "annotated book.epub"
        subprocess.run(
            [cli, "annotate", source, "--output", annotated],
            check=True,
            cwd=root,
            env=environment,
        )
        if sha256(source.read_bytes()).digest() != source_sha:
            raise RuntimeError("Portable CLI changed the source EPUB.")
        if not annotated.is_file() or not annotated.read_bytes().startswith(b"PK"):
            raise RuntimeError("Portable CLI did not create an EPUB archive.")
        subprocess.run([cli, "--version"], check=True, cwd=root, env=environment)
        with subprocess.Popen(
            [app, "--no-browser", "--port", "0"],
            cwd=root,
            env=environment,
            stdout=subprocess.PIPE,
            text=True,
        ) as server:
            try:
                assert server.stdout is not None
                line: queue.Queue[str] = queue.Queue(maxsize=1)
                thread = threading.Thread(target=_read_line, args=(server.stdout, line))
                thread.start()
                try:
                    url = line.get(timeout=30).strip().removeprefix("Open ")
                except queue.Empty as exc:
                    raise RuntimeError("Portable server did not start") from exc
                with urlopen(
                    Request(url + "api/sample", data=b""), timeout=20
                ) as reply:
                    identifier = json.load(reply)["id"]
                request = Request(
                    f"{url}api/books/{identifier}/preview",
                    data=b"{}",
                    headers={"Content-Type": "application/json"},
                )
                with urlopen(request, timeout=30) as reply:
                    revision = json.load(reply)["revision"]
                request = Request(
                    f"{url}api/books/{identifier}/export",
                    data=json.dumps({"revision": revision}).encode(),
                    headers={"Content-Type": "application/json"},
                )
                with urlopen(request, timeout=60) as reply:
                    downloaded = reply.read()
                    if not downloaded.startswith(b"PK"):
                        raise RuntimeError(
                            "Portable sample export was not an EPUB archive"
                        )
                    (root / "browser-download.epub").write_bytes(downloaded)
                if args.browser:
                    _smoke_browser(url, source, cli, root, environment)
            finally:
                if os.name == "nt":
                    server.terminate()
                else:
                    server.send_signal(signal.SIGINT)
                try:
                    server.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()


if __name__ == "__main__":
    main()
