from __future__ import annotations

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from test_chaptarr import post
from test_chaptarr import receiver as receiver

from glossleaf import chaptarr, cli
from glossleaf.archive import Book
from glossleaf.chaptarr import ChaptarrServer
from glossleaf.preview import sample_bytes
from glossleaf.render import AnnotationPlan, apply_plan


def _book(server: ChaptarrServer, relative: str, content: bytes | None = None) -> Path:
    source = server.settings.input_root / relative
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(sample_bytes() if content is None else content)
    return source


def _notify(server: ChaptarrServer, *paths: str) -> tuple[int, object]:
    status, result, _ = post(
        server,
        {
            "eventType": "Download",
            "bookFiles": [{"path": f"/ebooks/{path}"} for path in paths],
        },
    )
    return status, result


def _counts(
    *, completed: int = 0, skipped: int = 0, ignored: int = 0, failed: int = 0
) -> dict[str, int]:
    return dict(completed=completed, skipped=skipped, ignored=ignored, failed=failed)


def test_publishes_ruby_once_and_preserves_original(receiver: ChaptarrServer) -> None:
    source = _book(receiver, "Author/Book.epub")
    original = source.read_bytes()
    destination = receiver.settings.output_root / "Author/Book.epub"

    assert _notify(receiver, "Author/Book.epub", "Author/Book.epub") == (
        200,
        _counts(completed=1),
    )
    published = destination.read_bytes()
    timestamp = destination.stat().st_mtime_ns
    with ZipFile(destination) as archive:
        assert any(b"<ruby" in archive.read(name) for name in archive.namelist())
    assert _notify(receiver, "Author/Book.epub") == (200, _counts(skipped=1))
    assert destination.read_bytes() == published
    assert destination.stat().st_mtime_ns == timestamp
    assert source.read_bytes() == original
    assert list(receiver.settings.output_root.rglob("*.epub")) == [destination]


def test_skips_valid_book_without_hints_and_sanitizes_invalid_book(
    receiver: ChaptarrServer,
) -> None:
    path = _book(receiver, "no-hints.epub")
    with ZipFile(path) as original:
        members = [(entry, original.read(entry)) for entry in original.infolist()]
    with ZipFile(path, "w") as archive:
        for entry, data in members:
            if entry.filename == "chapter.xhtml":
                start = data.index(b"<body>")
                data = data[:start] + b"<body><p>We went home.</p></body></html>"
            archive.writestr(entry, data)
    _book(receiver, "bad.epub", b"invalid private content")

    assert _notify(receiver, "no-hints.epub", "bad.epub") == (
        500,
        _counts(ignored=1, failed=1),
    )
    assert not list(receiver.settings.output_root.iterdir())


@pytest.mark.parametrize(
    "kind", ["source-link", "source-parent", "destination-parent", "directory"]
)
def test_unsafe_files_and_parents_do_not_publish(
    receiver: ChaptarrServer,
    kind: str,
    tmp_path: Path,
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_book = outside / "book.epub"
    original = sample_bytes()
    outside_book.write_bytes(original)
    input_root = receiver.settings.input_root
    output_root = receiver.settings.output_root
    if kind == "source-link":
        (input_root / "book.epub").symlink_to(outside_book)
        relative = "book.epub"
    elif kind == "source-parent":
        (input_root / "linked").symlink_to(outside, target_is_directory=True)
        relative = "linked/book.epub"
    elif kind == "destination-parent":
        relative = "linked/book.epub"
        _book(receiver, relative)
        (output_root / "linked").symlink_to(outside, target_is_directory=True)
    else:
        relative = "book.epub"
        (input_root / relative).mkdir()

    assert _notify(receiver, relative) == (500, _counts(failed=1))
    assert outside_book.read_bytes() == original
    if kind != "destination-parent":
        assert not (output_root / relative).exists()
    assert not list(output_root.glob(".glossleaf-chaptarr-*"))


def test_missing_parent_and_oversized_source_are_failed(
    receiver: ChaptarrServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _book(receiver, "oversize.epub")
    monkeypatch.setattr(chaptarr, "MAX_ARCHIVE_BYTES", source.stat().st_size - 1)
    assert _notify(receiver, "missing/book.epub", "oversize.epub") == (
        500,
        _counts(failed=2),
    )
    assert not list(receiver.settings.output_root.rglob("*.epub"))


@pytest.mark.parametrize("kind", ["directory", "regular", "fifo"])
def test_held_replacement_is_refused(
    receiver: ChaptarrServer, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    source = _book(receiver, "swapped.epub")
    alternate = receiver.settings.input_root / "alternate"
    if kind == "directory":
        alternate.mkdir()
    elif kind == "fifo":
        if not hasattr(os, "mkfifo"):
            pytest.skip("This platform does not support named pipes in the filesystem")
        os.mkfifo(alternate)
    else:
        alternate.write_bytes(source.read_bytes())
    original_open = os.open

    def open_replacement(
        path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
        flags: int,
        mode: int = 0o777,
        *,
        dir_fd: int | None = None,
    ) -> int:
        is_leaf = path == source or (dir_fd is not None and path == Path(source.name))
        candidate = alternate if is_leaf else path
        return original_open(candidate, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "open", open_replacement)
    assert _notify(receiver, "swapped.epub") == (500, _counts(failed=1))
    assert not list(receiver.settings.output_root.iterdir())


@pytest.mark.parametrize("mode", ["grow", "modified", "replaced"])
def test_staging_change_removes_partial_copy(
    receiver: ChaptarrServer, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    content = sample_bytes()
    source = _book(receiver, "changed.epub", content)
    alternate = _book(receiver, "replacement.epub", b"different")
    monkeypatch.setattr(chaptarr, "MAX_ARCHIVE_BYTES", len(content))
    inode = source.stat().st_ino
    original_read = os.read
    changed = False

    def read_changing_source(fd: int, size: int) -> bytes:
        nonlocal changed
        if not changed and os.fstat(fd).st_ino == inode:
            changed = True
            if mode == "grow":
                with source.open("ab") as file:
                    file.write(b"over limit")
            elif mode == "modified":
                with source.open("r+b") as file:
                    file.truncate(1)
            else:
                alternate.replace(source)
        return original_read(fd, size)

    monkeypatch.setattr(os, "read", read_changing_source)
    assert _notify(receiver, "changed.epub") == (500, _counts(failed=1))
    assert changed
    assert not list(receiver.settings.output_root.iterdir())


@pytest.mark.parametrize("kind", ["regular", "directory", "symlink"])
def test_race_preserves_destination(
    receiver: ChaptarrServer, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    source = _book(receiver, "race.epub")
    original = source.read_bytes()
    destination = receiver.settings.output_root / source.name

    def race(
        _book: Book,
        output: Path,
        *,
        overwrite: bool,
        validation_timeout: float,
    ) -> None:
        assert not overwrite
        assert 0 < validation_timeout <= chaptarr.EVENT_SECONDS
        if kind == "regular":
            output.write_bytes(b"winning publication")
        elif kind == "directory":
            output.mkdir()
        else:
            output.symlink_to(source)
        raise FileExistsError(output)

    monkeypatch.setattr(chaptarr, "publish", race)
    if kind == "regular":
        assert _notify(receiver, source.name) == (200, _counts(skipped=1))
        assert destination.read_bytes() == b"winning publication"
    else:
        assert _notify(receiver, source.name) == (500, _counts(failed=1))
        assert destination.is_dir() if kind == "directory" else destination.is_symlink()
    assert source.read_bytes() == original
    assert not list(destination.parent.glob(".glossleaf-chaptarr-*"))


@pytest.mark.parametrize("kind", ["directory", "symlink", "dangling-symlink"])
def test_existing_unsafe_destination_is_refused(
    receiver: ChaptarrServer, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    source = _book(receiver, "book.epub")
    destination = receiver.settings.output_root / source.name
    if kind == "directory":
        destination.mkdir()
    else:
        target = source if kind == "symlink" else source.with_name("missing.epub")
        destination.symlink_to(target)

    def unexpected_read(_settings: chaptarr.Settings, _path: Path) -> Path:
        pytest.fail("Unsafe destinations must be rejected before source staging")

    monkeypatch.setattr(chaptarr, "_stage_source", unexpected_read)
    assert _notify(receiver, source.name) == (500, _counts(failed=1))
    assert destination.is_dir() if kind == "directory" else destination.is_symlink()
    assert not list(destination.parent.glob(".glossleaf-chaptarr-*"))


def test_contention_returns_retryable_response(
    receiver: ChaptarrServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    _book(receiver, "book.epub")
    started = threading.Event()
    release = threading.Event()
    original_publish = cli.publish

    def delayed_publish(
        book: Book,
        output: Path,
        *,
        overwrite: bool,
        validation_timeout: float,
    ) -> bool:
        started.set()
        assert release.wait(timeout=10)
        return original_publish(
            book, output, overwrite=overwrite, validation_timeout=validation_timeout
        )

    monkeypatch.setattr(chaptarr, "publish", delayed_publish)
    with ThreadPoolExecutor(max_workers=1) as executor:
        first = executor.submit(_notify, receiver, "book.epub")
        try:
            assert started.wait(timeout=10)
            status, body = _notify(receiver, "book.epub")
            assert status == 503
            assert isinstance(body, dict)
            assert body["completed"] == 0
        finally:
            release.set()
        assert first.result(timeout=10) == (200, _counts(completed=1))
    assert _notify(receiver, "book.epub") == (200, _counts(skipped=1))


def test_deadline_stops_batch_then_replay_finishes(
    receiver: ChaptarrServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    _book(receiver, "first.epub")
    _book(receiver, "second.epub")
    original_publish = cli.publish
    current = 0.0

    def advance_after_publish(
        book: Book,
        output: Path,
        *,
        overwrite: bool,
        validation_timeout: float,
    ) -> bool:
        nonlocal current
        result = original_publish(
            book, output, overwrite=overwrite, validation_timeout=validation_timeout
        )
        if output.name == "first.epub":
            current += chaptarr.EVENT_SECONDS
        return result

    monkeypatch.setattr(
        chaptarr,
        "time",
        SimpleNamespace(monotonic=lambda: current, perf_counter=time.perf_counter),
    )
    monkeypatch.setattr(chaptarr, "publish", advance_after_publish)
    assert _notify(receiver, "first.epub", "second.epub") == (
        503,
        _counts(completed=1, failed=1),
    )
    output = receiver.settings.output_root
    assert (output / "first.epub").is_file()
    assert not (output / "second.epub").exists()
    assert _notify(receiver, "first.epub", "second.epub") == (
        200,
        _counts(completed=1, skipped=1),
    )


def test_deadline_expiring_during_render_prevents_publication(
    receiver: ChaptarrServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    _book(receiver, "book.epub")
    original_apply = apply_plan
    current = 0.0

    def advance_after_render(book: Book, plan: AnnotationPlan) -> None:
        nonlocal current
        original_apply(book, plan)
        current += chaptarr.EVENT_SECONDS

    monkeypatch.setattr(
        chaptarr,
        "time",
        SimpleNamespace(monotonic=lambda: current, perf_counter=time.perf_counter),
    )
    monkeypatch.setattr(chaptarr, "apply_plan", advance_after_render)
    assert _notify(receiver, "book.epub") == (503, _counts(failed=1))
    assert not list(receiver.settings.output_root.iterdir())
