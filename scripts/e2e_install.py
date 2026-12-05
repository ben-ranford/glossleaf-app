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
from dataclasses import dataclass
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import TextIO
from xml.etree import ElementTree
from zipfile import ZipFile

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
    """Create representative saved files with the legacy density setting."""
    beside = directory / "saved-beside.toml"
    levelled = directory / "saved-levelled.toml"
    advanced = directory / "saved-advanced.toml"
    beside.write_text(
        'schema_version = 1\nlanguage = "en"\nplacement = "beside"\n'
        'density = "sparse"\nknown_words = []\n',
        encoding="utf-8",
    )
    levelled.write_text(
        'schema_version = 2\nlanguage = "en"\nreading_level = "A1"\n'
        'placement = "above"\ndensity = "sparse"\nknown_words = []\n',
        encoding="utf-8",
    )
    advanced.write_text(
        'schema_version = 3\nreading_level = "A1"\ndensity = "sparse"\n'
        '[advanced]\nenabled = false\nprovider = "lmstudio"\nmodel = "saved-model"\n',
        encoding="utf-8",
    )
    return beside, levelled, advanced


XHTML = "{http://www.w3.org/1999/xhtml}"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
FIXTURE_GLOSSES = {
    "eddy": "swirl",
    "silt": "fine river mud",
    "slackened": "became less tight",
}


@dataclass(frozen=True)
class FixtureHint:
    placement: str
    gloss: str
    language: str | None
    xml_language: str | None


@dataclass(frozen=True)
class FixtureReading:
    chapter: bytes
    hints: dict[tuple[int, int], FixtureHint]
    other_members: dict[str, bytes]


def fixture_reading(path: Path) -> FixtureReading:
    """Record each hint at its source paragraph and end offset, then remove it."""
    with ZipFile(path) as book:
        chapter = ElementTree.fromstring(book.read("control.xhtml"))
        other_members = {
            name: book.read(name) for name in book.namelist() if name != "control.xhtml"
        }
    hints: dict[tuple[int, int], FixtureHint] = {}
    for index, paragraph in enumerate(chapter.iter(f"{XHTML}p")):
        offset = len(paragraph.text or "")
        previous: ElementTree.Element | None = None
        for child in list(paragraph):
            tail = child.tail or ""
            if child.tag == f"{XHTML}ruby":
                base = child.text or ""
                gloss = child.find(f"{XHTML}rt")
                assert base and len(child) == 1 and gloss is not None
                assert gloss.text and not len(gloss) and not gloss.tail
                hint = FixtureHint(
                    "above", gloss.text, gloss.get("lang"), gloss.get(XML_LANG)
                )
            elif child.tag == f"{XHTML}span" and child.get("class") == "glossleaf-hint":
                base = ""
                gloss_text = child.text or ""
                assert gloss_text.startswith(" (") and gloss_text.endswith(")")
                assert not len(child)
                hint = FixtureHint(
                    "beside", gloss_text[2:-1], child.get("lang"), child.get(XML_LANG)
                )
            else:
                offset += sum(map(len, child.itertext())) + len(tail)
                previous = child
                continue
            offset += len(base)
            assert (index, offset) not in hints
            hints[index, offset] = hint
            paragraph.remove(child)
            if previous is None:
                paragraph.text = (paragraph.text or "") + base + tail
            else:
                previous.tail = (previous.tail or "") + base + tail
            offset += len(tail)
    assert chapter.find(f".//{XHTML}ruby") is None
    assert chapter.find(f".//{XHTML}span[@class='glossleaf-hint']") is None
    return FixtureReading(ElementTree.tostring(chapter), hints, other_members)


def expected_fixture_hints(
    source: FixtureReading, placement: str, limit: int | None = None
) -> dict[tuple[int, int], FixtureHint]:
    chapter = ElementTree.fromstring(source.chapter)
    hints = {}
    for index, paragraph in enumerate(chapter.iter(f"{XHTML}p")):
        text = "".join(paragraph.itertext())
        for word, gloss in FIXTURE_GLOSSES.items():
            # A line break follows "slackened" with no whitespace in itertext().
            start = text.find(word)
            if start >= 0:
                hints[index, start + len(word)] = FixtureHint(
                    placement, gloss, "en", "en"
                )
    assert len(hints) == len(FIXTURE_GLOSSES)
    return dict(sorted(hints.items())[:limit])


def verify_fixture_conversion(
    cli: Path,
    fixture: Path,
    output: Path,
    expected: dict[str, object],
    *options: str | Path,
    limit: int | None = None,
) -> None:
    source = fixture.read_bytes()
    original = fixture_reading(fixture)
    conversion = subprocess.run(
        [cli, "annotate", fixture, "--output", output, "--json", *options],
        check=True,
        capture_output=True,
        text=True,
    )
    expected_hints = expected_fixture_hints(original, str(expected["placement"]), limit)
    report = json.loads(conversion.stdout)
    for key, value in {
        "status": "completed",
        "validator": "passed",
        "hints": len(expected_hints),
        **expected,
    }.items():
        if report[key] != value:
            raise RuntimeError(f"{output.name} changed {key}: {report[key]!r}")
    epubcheck(output)
    reading = fixture_reading(output)
    assert reading.chapter == original.chapter, output
    assert reading.hints == expected_hints, (output, reading.hints)
    assert fixture.read_bytes() == source, fixture


def verify_saved_profiles(cli: Path, fixture: Path, directory: Path) -> None:
    profiles = saved_profiles(directory)
    for schema, profile in enumerate(profiles, start=1):
        original_profile = profile.read_bytes()
        expected: dict[str, object] = {
            "profile_version": schema,
            "placement": "beside" if schema == 1 else "above",
            "language": "en",
        }
        if schema >= 2:
            expected.update(reading_level="A1", hint_type="define", density="sparse")
        if schema == 3:
            expected.update(advanced=False, advanced_provider="lmstudio")
        verify_fixture_conversion(
            cli,
            fixture,
            directory / f"profile-{schema}.epub",
            expected,
            "--profile",
            profile,
            limit=1,
        )
        assert profile.read_bytes() == original_profile, profile

    levelled = profiles[1]
    original_profile = levelled.read_bytes()
    expected = {
        "profile_version": 2,
        "placement": "above",
        "language": "en",
        "reading_level": "A1",
        "hint_type": "define",
        "density": "unlimited",
    }
    verify_fixture_conversion(
        cli,
        fixture,
        directory / "profile-unlimited.epub",
        expected,
        "--profile",
        levelled,
        "--density",
        "unlimited",
    )
    verify_fixture_conversion(
        cli,
        fixture,
        directory / "profile-maximum.epub",
        {**expected, "max_hints": 2},
        "--profile",
        levelled,
        "--density",
        "unlimited",
        "--max-hints",
        "2",
        limit=2,
    )
    assert levelled.read_bytes() == original_profile, levelled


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

        verify_fixture_conversion(
            cli,
            fixture,
            root / "annotated.epub",
            {"profile_version": 1, "placement": "above", "language": "en"},
        )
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
