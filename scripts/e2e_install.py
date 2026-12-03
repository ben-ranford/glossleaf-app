"""Exercise installed CLI and browser flows without importing the checkout."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import queue
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import TextIO

from e2e_chaptarr import exercise as exercise_chaptarr
from e2e_lmstudio_stub import LMStudioStub

ROOT = Path(__file__).parents[1]


def executable(environment: Path, name: str) -> Path:
    directory = environment / ("Scripts" if os.name == "nt" else "bin")
    suffix = ".exe" if os.name == "nt" else ""
    candidate = directory / f"{name}{suffix}"
    if not candidate.is_file():
        raise RuntimeError(f"Installed command is missing: {candidate}")
    return candidate


def read_line(stream: TextIO, lines: queue.Queue[str]) -> None:
    lines.put(stream.readline())


def epubcheck(path: Path) -> None:
    validator = os.environ.get("GLOSSLEAF_EPUBCHECK_PATH", "epubcheck")
    subprocess.run([validator, str(path)], check=True)


def invoke_browser(url: str, fixture: Path, downloads: Path, engine: str) -> None:
    subprocess.run(
        [
            "node",
            str(ROOT / "scripts/e2e_browser.mjs"),
            url,
            str(fixture),
            str(downloads),
            engine,
        ],
        check=True,
    )
    for name in (
        "sample-keyboard-mobile.epub",
        "sample-keyboard-wide.epub",
        "sample-preview-retried.epub",
        "sample-above.epub",
        "sample-advanced.epub",
        "uploaded-beside.epub",
    ):
        output = downloads / name
        if not output.is_file() or not output.read_bytes().startswith(b"PK"):
            raise RuntimeError(f"Browser did not download a valid EPUB: {name}")
        epubcheck(output)


def saved_profiles(directory: Path) -> tuple[Path, Path, Path]:
    """Return profiles covering each schema accepted by Glossleaf 0.3.0."""
    advanced = directory / "saved-advanced.toml"
    advanced.write_text(
        'schema_version = 3\nreading_level = "A1"\n'
        '[advanced]\nenabled = false\nprovider = "lmstudio"\nmodel = "saved-model"\n',
        encoding="utf-8",
    )
    return (
        ROOT / "profiles/reader-beside.toml",
        ROOT / "profiles/reader-level-a1.toml",
        advanced,
    )


def verify_saved_profiles(cli: Path, fixture: Path, directory: Path) -> None:
    source = fixture.read_bytes()
    for schema, profile in enumerate(saved_profiles(directory), start=1):
        original_profile = profile.read_bytes()
        output = directory / f"profile-{schema}.epub"
        conversion = subprocess.run(
            [
                cli,
                "annotate",
                fixture,
                "--profile",
                profile,
                "--output",
                output,
                "--json",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        report = json.loads(conversion.stdout)
        expected = {
            "status": "completed",
            "validator": "passed",
            "hints": 1,
            "profile_version": schema,
            "placement": "beside" if schema == 1 else "above",
            "language": "en",
        }
        if schema >= 2:
            expected.update(reading_level="A1", hint_type="define", density="sparse")
        if schema == 3:
            expected.update(advanced=False, advanced_provider="lmstudio")
        for key, value in expected.items():
            if report[key] != value:
                raise RuntimeError(
                    f"Saved profile schema {schema} changed {key}: {report[key]!r}"
                )
        epubcheck(output)
        if fixture.read_bytes() != source or profile.read_bytes() != original_profile:
            raise RuntimeError(f"Saved profile schema {schema} changed its input")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", type=Path)
    parser.add_argument("--engine", choices=("chromium", "webkit"), default="chromium")
    args = parser.parse_args()
    wheel = args.wheel.resolve()
    if not wheel.is_file():
        raise SystemExit(f"Wheel does not exist: {wheel}")

    with tempfile.TemporaryDirectory(prefix="glossleaf-e2e-") as temporary:
        root = Path(temporary)
        fixture = root / "original.epub"
        subprocess.run(
            [
                sys.executable,
                str(ROOT / "tests/fixtures/rendering/build_fixture.py"),
                "--plain",
                "--output",
                str(fixture),
            ],
            check=True,
        )
        original_hash = hashlib.sha256(fixture.read_bytes()).digest()
        environment = root / "installed"
        subprocess.run(
            ["uv", "venv", "--python", sys.executable, environment], check=True
        )
        python = executable(environment, "python")
        subprocess.run(["uv", "pip", "install", "--python", python, wheel], check=True)
        cli = executable(environment, "glossleaf")
        web = executable(environment, "glossleaf-web")
        chaptarr = executable(environment, "glossleaf-chaptarr")

        books = root / "books"
        books.mkdir()
        shutil.copy2(fixture, books / fixture.name)
        folder_output = root / "folder-output"
        report = subprocess.run(
            [
                cli,
                "annotate",
                "--folder",
                books,
                "--output",
                folder_output,
                "--json",
                "--dry-run",
            ],
            check=True,
            text=True,
            capture_output=True,
        )
        if json.loads(report.stdout)["books"][0]["status"] != "dry-run":
            raise RuntimeError("Folder dry run did not report dry-run status")
        if folder_output.exists():
            raise RuntimeError("Folder dry run created an output directory")

        annotated = root / "annotated.epub"
        subprocess.run(
            [cli, "annotate", fixture, "--output", annotated, "--density", "dense"],
            check=True,
        )
        if hashlib.sha256(fixture.read_bytes()).digest() != original_hash:
            raise RuntimeError("Installed CLI changed the original EPUB")
        epubcheck(annotated)
        verify_saved_profiles(cli, fixture, root)

        subprocess.run(
            [cli, "annotate", "--folder", books, "--output", folder_output, "--json"],
            check=True,
        )
        epubcheck(folder_output / fixture.name)

        chaptarr_input = root / "chaptarr-input"
        chaptarr_output = root / "chaptarr-output"
        relative_book = Path("library") / fixture.name
        (chaptarr_input / relative_book.parent).mkdir(parents=True)
        chaptarr_output.mkdir()
        shutil.copy2(fixture, chaptarr_input / relative_book)
        chaptarr_password = "e2e-password"
        chaptarr_environment = os.environ | {
            "GLOSSLEAF_CHAPTARR_PASSWORD": chaptarr_password,
            "GLOSSLEAF_CHAPTARR_INPUT_ROOT": str(chaptarr_input),
            "GLOSSLEAF_CHAPTARR_OUTPUT_ROOT": str(chaptarr_output),
        }
        with subprocess.Popen(
            [chaptarr, "--port", "0"],
            stdout=subprocess.PIPE,
            text=True,
            env=chaptarr_environment,
        ) as receiver:
            try:
                assert receiver.stdout is not None
                receiver_lines: queue.Queue[str] = queue.Queue(maxsize=1)
                threading.Thread(
                    target=read_line, args=(receiver.stdout, receiver_lines)
                ).start()
                try:
                    url = (
                        receiver_lines.get(timeout=30)
                        .strip()
                        .removeprefix("Chaptarr webhook: ")
                    )
                except queue.Empty as error:
                    raise RuntimeError(
                        "Installed Chaptarr receiver did not start"
                    ) from error
                if not url.endswith("/chaptarr"):
                    raise RuntimeError(
                        "Installed Chaptarr receiver reported an invalid URL"
                    )
                exercise_chaptarr(
                    url.removesuffix("chaptarr"),
                    password=chaptarr_password,
                    input_root=chaptarr_input,
                    output_root=chaptarr_output,
                    relative_book=relative_book,
                    validate=epubcheck,
                )
            finally:
                if os.name == "nt":
                    receiver.terminate()
                else:
                    receiver.send_signal(signal.SIGINT)
                receiver.wait(timeout=30)

        LMStudioStub.requested_models = False
        LMStudioStub.requested_chat = False
        with ThreadingHTTPServer(("127.0.0.1", 0), LMStudioStub) as stub:
            threading.Thread(target=stub.serve_forever, daemon=True).start()
            server_environment = os.environ | {
                "GLOSSLEAF_LMSTUDIO_BASE_URL": f"http://127.0.0.1:{stub.server_port}/v1",
                "GLOSSLEAF_LMSTUDIO_MODEL": "stub-model",
            }
            with subprocess.Popen(
                [web, "--port", "0"],
                stdout=subprocess.PIPE,
                text=True,
                env=server_environment,
            ) as server:
                try:
                    assert server.stdout is not None
                    lines: queue.Queue[str] = queue.Queue(maxsize=1)
                    threading.Thread(
                        target=read_line, args=(server.stdout, lines)
                    ).start()
                    try:
                        url = lines.get(timeout=30).strip().removeprefix("Open ")
                    except queue.Empty as error:
                        raise RuntimeError(
                            "Installed web server did not start"
                        ) from error
                    invoke_browser(url, fixture, root / "downloads", args.engine)
                    if hashlib.sha256(fixture.read_bytes()).digest() != original_hash:
                        raise RuntimeError(
                            "Installed browser changed the original EPUB"
                        )
                    if not LMStudioStub.requested_chat:
                        raise RuntimeError(
                            "Browser E2E did not dispatch the LM Studio stub"
                        )
                finally:
                    if os.name == "nt":
                        server.terminate()
                    else:
                        server.send_signal(signal.SIGINT)
                    server.wait(timeout=30)
                    stub.shutdown()


if __name__ == "__main__":
    main()
