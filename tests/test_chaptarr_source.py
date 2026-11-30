from __future__ import annotations

import os
import stat
from ctypes import c_void_p
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import SimpleNamespace
from typing import Any, cast

import pytest

from glossleaf import chaptarr
from glossleaf.selection import Profile


@pytest.fixture
def library(tmp_path: Path) -> chaptarr.Settings:
    source, output = tmp_path / "library", tmp_path / "output"
    source.mkdir()
    output.mkdir()
    return chaptarr.Settings(
        source, output, PurePosixPath("/ebooks"), "secret", Profile()
    )


@pytest.mark.skipif(os.name == "nt", reason="Tests POSIX directory-relative opens")
@pytest.mark.parametrize("before_parent_open", [True, False])
def test_source_open_stays_anchored_across_ancestor_replacement(
    library: chaptarr.Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    before_parent_open: bool,
) -> None:
    real_parent = library.input_root / "series"
    real_parent.mkdir()
    (real_parent / "book.epub").write_bytes(b"original")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "book.epub").write_bytes(b"outside mount")
    original_open = os.open

    def open_during_move(
        path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
        flags: int,
        mode: int = 0o777,
        *,
        dir_fd: int | None = None,
    ) -> int:
        trigger = "series" if before_parent_open else Path("book.epub")
        if path == trigger and dir_fd is not None:
            real_parent.rename(real_parent.with_name("original-series"))
            real_parent.symlink_to(outside, target_is_directory=True)
        return original_open(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "open", open_during_move)
    if before_parent_open:
        with pytest.raises(OSError):
            chaptarr._stage_source(library, Path("series/book.epub"))
        assert not list(library.output_root.iterdir())
    else:
        staged = chaptarr._stage_source(library, Path("series/book.epub"))
        assert staged.read_bytes() == b"original"
    assert (outside / "book.epub").read_bytes() == b"outside mount"


@pytest.mark.parametrize("junction", [True, False])
def test_windows_source_rejects_junction_or_outside_handle(
    library: chaptarr.Settings, monkeypatch: pytest.MonkeyPatch, junction: bool
) -> None:
    parent = library.input_root / "series"
    parent.mkdir()
    source = parent / "book.epub"
    source.write_bytes(b"contents")
    lstat = os.lstat

    def windows_metadata(path: Path, *, dir_fd: int | None = None) -> os.stat_result:
        details = lstat(path, dir_fd=dir_fd)
        if junction and path == parent:
            return cast(
                os.stat_result,
                SimpleNamespace(
                    st_mode=details.st_mode,
                    st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT,
                ),
            )
        return details

    def outside_path(descriptor: int) -> PureWindowsPath:
        assert os.fstat(descriptor).st_size == len(b"contents")
        return PureWindowsPath("C:/outside/book.epub")

    monkeypatch.setattr(chaptarr, "_DIR_FD_SOURCE", False)
    monkeypatch.setattr(os, "lstat", windows_metadata)
    monkeypatch.setattr(chaptarr, "_windows_file_path", outside_path)
    with pytest.raises(
        OSError, match="unsafe directory" if junction else "unsafe source"
    ):
        chaptarr._stage_source(library, Path("series/book.epub"))
    assert not list(library.output_root.iterdir())


@pytest.mark.skipif(os.name == "nt", reason="Simulates the Windows handle verifier")
@pytest.mark.parametrize("matching_path", [True, False])
def test_windows_source_requires_exact_handle_path(
    library: chaptarr.Settings, monkeypatch: pytest.MonkeyPatch, matching_path: bool
) -> None:
    source = library.input_root / "book.epub"
    source.write_bytes(b"contents")
    monkeypatch.setattr(chaptarr, "_DIR_FD_SOURCE", False)
    actual = source if matching_path else source.with_name("Book.epub")
    monkeypatch.setattr(
        chaptarr, "_windows_file_path", lambda _: PureWindowsPath(actual)
    )
    if matching_path:
        staged = chaptarr._stage_source(library, Path("book.epub"))
        assert staged.read_bytes() == b"contents"
    else:
        with pytest.raises(OSError, match="unsafe source"):
            chaptarr._stage_source(library, Path("book.epub"))
        assert not list(library.output_root.iterdir())


def test_windows_source_refuses_missing_parent(
    library: chaptarr.Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(chaptarr, "_DIR_FD_SOURCE", False)
    with pytest.raises(FileNotFoundError):
        chaptarr._stage_source(library, Path("missing/book.epub"))
    assert not list(library.output_root.iterdir())


@pytest.mark.parametrize(
    ("wire_path", "return_value", "expected"),
    [
        (r"\\?\C:\books\book.epub", None, r"C:\books\book.epub"),
        (r"\\?\UNC\server\books\book.epub", None, r"\\server\books\book.epub"),
        ("", 0, None),
        ("", 32768, None),
    ],
)
def test_win32_final_path_detection(
    monkeypatch: pytest.MonkeyPatch,
    wire_path: str,
    return_value: int | None,
    expected: str | None,
) -> None:
    def query(handle: c_void_p, buffer: Any, size: int, flags: int) -> int:
        assert (handle.value, size, flags) == (97, len(buffer), 0)
        buffer.value = wire_path
        return len(wire_path) if return_value is None else return_value

    def create_kernel(name: str, *, use_last_error: bool) -> SimpleNamespace:
        assert name == "kernel32" and use_last_error
        return SimpleNamespace(GetFinalPathNameByHandleW=query)

    def fake_msvcrt(descriptor: int) -> int:
        assert descriptor == 12
        return 97

    def load(name: str) -> SimpleNamespace:
        if name == "msvcrt":
            return SimpleNamespace(get_osfhandle=fake_msvcrt)
        assert name == "ctypes"
        return SimpleNamespace(WinDLL=create_kernel)

    monkeypatch.setattr(chaptarr, "import_module", load)
    if expected is None:
        with pytest.raises(OSError, match="could not verify source location"):
            chaptarr._windows_file_path(12)
    else:
        assert chaptarr._windows_file_path(12) == PureWindowsPath(expected)
