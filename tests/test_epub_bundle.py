"""Acceptance tests for EPUB directories expanded by Finder."""

from __future__ import annotations

import os
import stat
import time
from pathlib import Path
from typing import BinaryIO, cast
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import pytest

import glossleaf.archive as archive_module
from glossleaf.archive import Book, EPUBError
from glossleaf.cli import publish


def _entries() -> dict[str, bytes]:
    return {
        "mimetype": b"application/epub+zip",
        "META-INF/container.xml": (
            b'<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            b'<rootfiles><rootfile full-path="OEBPS/book.opf" '
            b'media-type="application/oebps-package+xml"/></rootfiles></container>'
        ),
        "OEBPS/book.opf": (
            b'<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
            b'<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            b"<dc:language>en</dc:language></metadata><manifest>"
            b'<item id="chapter" href="text/chapter.xhtml" '
            b'media-type="application/xhtml+xml"/></manifest><spine>'
            b'<itemref idref="chapter"/></spine></package>'
        ),
        "OEBPS/text/chapter.xhtml": (
            b"<html xmlns='http://www.w3.org/1999/xhtml'><body><p>"
            b"A quiet chapter.</p></body></html>"
        ),
    }


def _bundle(directory: Path, entries: dict[str, bytes] | None = None) -> Path:
    directory.mkdir()
    for name, content in (_entries() if entries is None else entries).items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return directory


def _snapshot(directory: Path) -> dict[str, tuple[bytes, int]]:
    return {
        path.relative_to(directory).as_posix(): (
            path.read_bytes(),
            stat.S_IMODE(path.stat().st_mode),
        )
        for path in directory.rglob("*")
        if path.is_file() and not path.is_symlink()
    }


def test_reads_finder_expanded_epub_without_changing_the_bundle(
    tmp_path: Path,
) -> None:
    bundle = _bundle(tmp_path / "A Book.epub")
    before = _snapshot(bundle)

    book = Book.read(bundle)

    assert book.path == bundle
    assert list(book.entries) == [
        "mimetype",
        "META-INF/container.xml",
        "OEBPS/book.opf",
        "OEBPS/text/chapter.xhtml",
    ]
    assert book.chapters == ("OEBPS/text/chapter.xhtml",)
    assert book.entries["mimetype"].info.compress_type == ZIP_STORED
    assert all(
        entry.info.compress_type == ZIP_DEFLATED
        for name, entry in book.entries.items()
        if name != "mimetype"
    )
    assert _snapshot(bundle) == before


def test_publishes_bundle_as_a_standard_epub_zip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle = _bundle(tmp_path / "expanded.epub")
    before = _snapshot(bundle)
    output = tmp_path / "annotated.epub"
    monkeypatch.setattr("glossleaf.cli._validate", lambda _: None)

    assert publish(Book.read(bundle), output, overwrite=False)

    assert output.is_file()
    assert not output.is_dir()
    with ZipFile(output) as archive:
        infos = archive.infolist()
        assert infos[0].filename == "mimetype"
        assert infos[0].compress_type == ZIP_STORED
        assert archive.read("mimetype") == b"application/epub+zip"
    assert Book.read(output).chapters == ("OEBPS/text/chapter.xhtml",)
    assert _snapshot(bundle) == before


@pytest.mark.parametrize("link_name", ["linked.xhtml", "META-INF"])
def test_rejects_bundle_symlinks_before_reading_members(
    tmp_path: Path, link_name: str
) -> None:
    bundle = _bundle(tmp_path / "linked.epub")
    target = bundle / "OEBPS/text/chapter.xhtml"
    link = bundle / link_name
    if link_name == "META-INF":
        (link / "container.xml").unlink()
        link.rmdir()
        link.symlink_to(bundle / "OEBPS")
    else:
        link.symlink_to(target)

    with pytest.raises(EPUBError, match="symbolic link"):
        Book.read(bundle)


def test_rejects_symlinked_bundle_root(tmp_path: Path) -> None:
    bundle = _bundle(tmp_path / "real.epub")
    alias = tmp_path / "alias.epub"
    alias.symlink_to(bundle, target_is_directory=True)

    with pytest.raises(EPUBError, match="real directory"):
        Book.read(alias)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="requires POSIX FIFOs")
def test_rejects_special_files_in_a_bundle(tmp_path: Path) -> None:
    bundle = _bundle(tmp_path / "special.epub")
    os.mkfifo(bundle / "OEBPS/text/stream.xhtml")

    with pytest.raises(EPUBError, match="non-regular file"):
        Book.read(bundle)


def test_refuses_a_member_replaced_between_scan_and_read(tmp_path: Path) -> None:
    bundle = _bundle(tmp_path / "changed.epub")
    member = bundle / "OEBPS/text/chapter.xhtml"
    expected = member.stat()
    replacement = bundle / "replacement.xhtml"
    replacement.write_bytes(b"replacement")
    member.unlink()
    member.symlink_to(replacement)

    directory_fd = os.open(member.parent, os.O_RDONLY)
    try:
        with pytest.raises(EPUBError, match="Could not read|changed during reading"):
            archive_module._read_bundle_file(directory_fd, member.name, expected)
    finally:
        os.close(directory_fd)


class _EarlyEOF:
    """A binary member that ends before the checked source size."""

    def __init__(self, member: BinaryIO) -> None:
        self.member = member

    def __enter__(self) -> _EarlyEOF:
        return self

    def __exit__(self, *_: object) -> None:
        self.member.close()

    def fileno(self) -> int:
        return self.member.fileno()

    def read(self, _: int) -> bytes:
        return b""


def test_rejects_member_that_ends_before_its_checked_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle = _bundle(tmp_path / "short-read.epub")
    member = bundle / "OEBPS/text/chapter.xhtml"
    original_fdopen = os.fdopen

    def early_eof_fdopen(
        descriptor: int, mode: str, *, closefd: bool = True
    ) -> _EarlyEOF:
        member = cast(BinaryIO, original_fdopen(descriptor, mode, closefd=closefd))
        return _EarlyEOF(member)

    monkeypatch.setattr(os, "fdopen", early_eof_fdopen)
    directory_fd = os.open(member.parent, os.O_RDONLY)
    try:
        with pytest.raises(EPUBError, match="changed during reading"):
            archive_module._read_bundle_file(directory_fd, member.name, member.stat())
    finally:
        os.close(directory_fd)


@pytest.mark.parametrize(
    ("source_year", "zip_year"),
    [(1970, 1980), (2108, 2107)],
)
def test_clamps_bundle_timestamps_to_the_zip_range(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    source_year: int,
    zip_year: int,
) -> None:
    member = _bundle(tmp_path / "timestamps.epub") / "mimetype"
    timestamp = time.struct_time((source_year, 1, 2, 3, 4, 5, 0, 2, -1))
    monkeypatch.setattr(time, "localtime", lambda _: timestamp)

    info = archive_module._bundle_info("mimetype", member.stat())

    assert info.date_time == (zip_year, 1, 2, 3, 4, 5)


def test_applies_entry_and_size_limits_to_bundles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry_limited = _bundle(tmp_path / "entries.epub")
    monkeypatch.setattr(archive_module, "MAX_ENTRIES", 3)
    with pytest.raises(EPUBError, match="more than"):
        Book.read(entry_limited)

    monkeypatch.setattr(archive_module, "MAX_ENTRIES", 10_000)
    monkeypatch.setattr(archive_module, "MAX_UNCOMPRESSED_BYTES", 1)
    with pytest.raises(EPUBError, match="expands beyond"):
        Book.read(_bundle(tmp_path / "oversized.epub"))


@pytest.mark.parametrize(
    "entries, message",
    [
        ({}, "empty"),
        ({"mimetype": b"not-an-epub"}, "mimetype"),
        (
            {**_entries(), "META-INF/encryption.xml": b"<encryption/>"},
            "DRM",
        ),
    ],
)
def test_rejects_empty_or_unsupported_bundle_content(
    tmp_path: Path, entries: dict[str, bytes], message: str
) -> None:
    bundle = _bundle(tmp_path / f"unsupported-{len(entries)}.epub", entries)

    with pytest.raises(EPUBError, match=message):
        Book.read(bundle)
