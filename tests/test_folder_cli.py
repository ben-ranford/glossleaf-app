"""End-to-end CLI coverage for non-recursive folder annotation."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import cast
from zipfile import ZipFile

import pytest

from glossleaf import cli
from glossleaf.advanced import AdvancedResult
from glossleaf.render import AnnotationPlan

GENERATOR = Path(__file__).parent / "fixtures/rendering/build_fixture.py"


def _source(directory: Path, name: str) -> Path:
    path = directory / name
    subprocess.run(
        [sys.executable, str(GENERATOR), "--plain", "--output", str(path)],
        check=True,
    )
    return path


def _expanded_epub(directory: Path, name: str) -> Path:
    """Build a Finder-style EPUB directory from the normal fixture generator."""
    archive = _source(directory, f"{name}.zip")
    bundle = directory / name
    with ZipFile(archive) as source:
        source.extractall(bundle)
    archive.unlink()
    return bundle


def _folder_command(source: Path, output: Path, *options: str) -> list[str]:
    return [
        "annotate",
        "--folder",
        str(source),
        "--output",
        str(output),
        *options,
    ]


def _report(capsys: pytest.CaptureFixture[str]) -> dict[str, object]:
    return cast(dict[str, object], json.loads(capsys.readouterr().out))


def _books(report: dict[str, object]) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], report["books"])


def test_folder_annotates_regular_epubs_in_name_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "library"
    source.mkdir()
    _source(source, "zeta.EPUB")
    _source(source, "A book.epub")
    _source(source, "nested.epub")
    (source / "notes.txt").write_text("leave this alone")
    nested = source / "series"
    nested.mkdir()
    _source(nested, "not-processed.epub")
    alias = source / "alias.epub"
    alias.symlink_to(source / "A book.epub")
    output = tmp_path / "annotated"
    monkeypatch.setattr(cli, "_validate", lambda _: None)

    assert (
        cli.main(_folder_command(source, output, "--json", "--density", "dense")) == 0
    )

    report = _report(capsys)
    assert report["status"] == "completed"
    assert (report["completed"], report["skipped"], report["failed"]) == (3, 0, 0)
    books = _books(report)
    assert [Path(str(item["input"])).name for item in books] == [
        "A book.epub",
        "nested.epub",
        "zeta.EPUB",
    ]
    assert all(item["status"] == "completed" for item in books)
    assert sorted(path.name for path in output.iterdir()) == [
        "A book.epub",
        "nested.epub",
        "zeta.EPUB",
    ]
    with ZipFile(output / "A book.epub") as book:
        assert b"<ruby>" in book.read("control.xhtml")
    assert not (output / "alias.epub").exists()
    assert not (output / "not-processed.epub").exists()


def test_folder_annotates_a_mixed_zip_and_expanded_epub_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "library"
    source.mkdir()
    _source(source, "zipped.epub")
    expanded = _expanded_epub(source, "A Finder Book.epub")
    ordinary = source / "ordinary.epub"
    ordinary.mkdir()
    (ordinary / "not-a-container.txt").write_text("not an EPUB")
    alias = source / "linked.epub"
    alias.symlink_to(expanded, target_is_directory=True)
    output = tmp_path / "annotated"
    monkeypatch.setattr(cli, "_validate", lambda _: None)

    assert (
        cli.main(_folder_command(source, output, "--json", "--density", "dense")) == 0
    )

    report = _report(capsys)
    assert [Path(str(item["input"])).name for item in _books(report)] == [
        "A Finder Book.epub",
        "zipped.epub",
    ]
    assert sorted(path.name for path in output.iterdir()) == [
        "A Finder Book.epub",
        "zipped.epub",
    ]
    for exported in output.iterdir():
        assert exported.is_file()
        with ZipFile(exported) as result:
            assert result.read("mimetype") == b"application/epub+zip"
            assert b"<ruby>" in result.read("control.xhtml")
            assert result.testzip() is None
    assert (ordinary / "not-a-container.txt").is_file()
    assert not (output / "ordinary.epub").exists()
    assert not (output / "linked.epub").exists()


def test_single_expanded_epub_exports_a_readable_zip_without_mutating_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = _expanded_epub(tmp_path, "Reader Copy.epub")
    output = tmp_path / "annotated.epub"
    original = {
        path.relative_to(bundle).as_posix(): path.read_bytes()
        for path in bundle.rglob("*")
        if path.is_file()
    }
    monkeypatch.setattr(cli, "_validate", lambda _: None)

    assert cli.main(["annotate", str(bundle), "--output", str(output), "--json"]) == 0

    assert _report(capsys)["status"] == "completed"
    assert output.is_file()
    with ZipFile(output) as result:
        assert result.read("mimetype") == b"application/epub+zip"
        assert b"<ruby>" in result.read("control.xhtml")
        assert result.testzip() is None
    assert {
        path.relative_to(bundle).as_posix(): path.read_bytes()
        for path in bundle.rglob("*")
        if path.is_file()
    } == original


def test_batch_rejects_an_output_root_inside_a_source_epub_bundle(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "library"
    source.mkdir()
    bundle = _expanded_epub(source, "Book.epub")
    output = bundle / "annotated"

    assert cli.main(_folder_command(source, output, "--json")) == 1

    report = _report(capsys)
    assert report["status"] == "failed"
    assert not output.exists()


def test_folder_rejects_an_expanded_epub_and_leaves_no_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = _expanded_epub(tmp_path, "Book.epub")
    output = tmp_path / "annotated"

    assert cli.main(_folder_command(bundle, output, "--json")) == 1

    report = _report(capsys)
    assert report["status"] == "failed"
    assert report["error"] == "Pass this EPUB bundle as a single book without --folder."
    assert not output.exists()


def test_single_book_rejects_an_output_inside_an_expanded_epub(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = _expanded_epub(tmp_path, "Book.epub")
    output = bundle / "OEBPS" / "annotated.epub"

    assert cli.main(["annotate", str(bundle), "--output", str(output), "--json"]) == 1

    assert _report(capsys)["status"] == "failed"
    assert not output.exists()


def test_folder_resumes_outputs_and_overwrite_reprocesses_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "library"
    source.mkdir()
    _source(source, "reader.epub")
    output = tmp_path / "annotated"
    output.mkdir()
    existing = output / "reader.epub"
    existing.write_bytes(b"keep me")
    monkeypatch.setattr(cli, "_validate", lambda _: None)

    assert cli.main(_folder_command(source, output, "--json")) == 0
    report = _report(capsys)
    assert (report["completed"], report["skipped"], report["failed"]) == (0, 1, 0)
    assert _books(report) == [
        {
            "input": str(source / "reader.epub"),
            "output": str(existing),
            "status": "skipped",
            "hints": 0,
            "validator": "not-run",
        }
    ]
    assert existing.read_bytes() == b"keep me"

    assert cli.main(_folder_command(source, output, "--json", "--overwrite")) == 0
    report = _report(capsys)
    assert (report["completed"], report["skipped"], report["failed"]) == (1, 0, 0)
    assert _books(report)[0]["status"] == "completed"
    assert existing.read_bytes() != b"keep me"


def test_folder_continues_after_bad_book_and_returns_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "library"
    source.mkdir()
    _source(source, "good.epub")
    (source / "broken.epub").write_bytes(b"not an EPUB")
    output = tmp_path / "annotated"
    monkeypatch.setattr(cli, "_validate", lambda _: None)

    assert cli.main(_folder_command(source, output, "--json")) == 1
    report = _report(capsys)
    assert (report["completed"], report["skipped"], report["failed"]) == (1, 0, 1)
    assert [item["status"] for item in _books(report)] == ["failed", "completed"]
    assert _books(report)[0]["error"]
    assert (output / "good.epub").is_file()


def test_folder_dry_run_has_no_output_side_effects(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "library"
    source.mkdir()
    _source(source, "reader.epub")
    output = tmp_path / "not-created"

    assert cli.main(_folder_command(source, output, "--json", "--dry-run")) == 0

    report = _report(capsys)
    assert report["status"] == "completed"
    assert _books(report)[0]["status"] == "dry-run"
    assert not output.exists()


def test_empty_folder_reports_no_books(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "empty"
    source.mkdir()
    output = tmp_path / "annotated"

    assert cli.main(_folder_command(source, output, "--json")) == 0

    report = _report(capsys)
    assert report["status"] == "no-books"
    assert (report["completed"], report["skipped"], report["failed"]) == (0, 0, 0)
    assert _books(report) == []
    assert output.is_dir()


def test_empty_folder_has_a_clear_human_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "empty"
    source.mkdir()

    assert cli.main(_folder_command(source, tmp_path / "annotated")) == 0

    assert capsys.readouterr().out == "No EPUB files found.\n"


@pytest.mark.parametrize("same", [True, False])
def test_folder_rejects_invalid_or_same_output_directory(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    same: bool,
) -> None:
    source = tmp_path / "library"
    source.mkdir()
    destination = source if same else tmp_path / "missing"
    if not same:
        source = tmp_path / "missing-input"

    assert cli.main(_folder_command(source, destination, "--json")) == 1

    report = _report(capsys)
    assert report["status"] == "failed"
    assert report["failed"] == 1
    assert _books(report) == []


@pytest.mark.parametrize("kind", ["file", "symlink"])
def test_folder_rejects_an_unsafe_output_directory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    source = tmp_path / "library"
    source.mkdir()
    output = tmp_path / "annotated"
    if kind == "file":
        output.write_text("not a folder")
    else:
        target = tmp_path / "target"
        target.mkdir()
        output.symlink_to(target, target_is_directory=True)

    assert cli.main(_folder_command(source, output, "--json")) == 1
    assert _report(capsys)["error"] == "Choose a real output folder."


def test_folder_prints_a_per_book_read_error_and_continues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "library"
    source.mkdir()
    (source / "bad.epub").write_bytes(b"not an EPUB")
    _source(source, "good.epub")
    output = tmp_path / "annotated"
    monkeypatch.setattr(cli, "_validate", lambda _: None)

    assert cli.main(_folder_command(source, output)) == 1

    streams = capsys.readouterr()
    assert "bad.epub: failed" in streams.out
    assert "bad.epub: failed" not in streams.err
    assert "good.epub: completed" in streams.out
    assert "not a valid ZIP archive" in streams.err


def test_folder_prints_top_level_error_without_a_book_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "missing"

    assert cli.main(_folder_command(missing, tmp_path / "annotated")) == 1

    streams = capsys.readouterr()
    assert streams.out == ""
    assert "Choose a real input folder." in streams.err


def test_folder_uses_one_selected_local_model_for_every_book(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = tmp_path / "library"
    source.mkdir()
    _source(source, "one.epub")
    _source(source, "two.epub")
    output = tmp_path / "annotated"
    chosen: list[tuple[str, bool]] = []
    resolved_models: list[str | None] = []

    def select(preferred: str | None, interactive: bool) -> str:
        chosen.append((preferred or "", interactive))
        return "local-reader"

    monkeypatch.setattr(cli, "_choose_model", select)
    monkeypatch.setattr(cli, "_validate", lambda _: None)

    def resolve(_: object, plan: AnnotationPlan) -> AdvancedResult:
        assert plan.profile.advanced is not None
        resolved_models.append(plan.profile.advanced.model)
        candidate = plan.candidates[0]
        resolved = replace(candidate, hint=replace(candidate.hint, text="short hint"))
        return AdvancedResult(
            replace(plan, candidates=(resolved,)), 1, 0, 1, 1, 0, 0, 0
        )

    monkeypatch.setattr(cli, "_resolve_advanced", resolve)
    assert (
        cli.main(
            _folder_command(
                source,
                output,
                "--json",
                "--advanced-provider",
                "lmstudio",
            )
        )
        == 0
    )

    report = _report(capsys)
    assert chosen == [("", False)]
    assert report["completed"] == 2
    assert resolved_models == ["local-reader", "local-reader"]


def test_folder_reports_progress_and_preserves_an_unsafe_existing_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "library"
    source.mkdir()
    _source(source, "bad.epub")
    _source(source, "good.epub")
    output = tmp_path / "annotated"
    output.mkdir()
    protected = tmp_path / "protected.epub"
    protected.write_bytes(b"protected")
    (output / "bad.epub").symlink_to(protected)
    monkeypatch.setattr(cli, "_validate", lambda _: None)

    assert cli.main(_folder_command(source, output)) == 1

    streams = capsys.readouterr()
    assert "bad.epub: failed" in streams.err
    assert "good.epub: completed" in streams.out
    assert "1 completed, 0 skipped, 1 failed" in streams.out
    assert protected.read_bytes() == b"protected"
    assert (output / "good.epub").is_file()


def test_folder_keeps_prior_skips_when_local_model_selection_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "library"
    source.mkdir()
    _source(source, "already-done.epub")
    _source(source, "next.epub")
    output = tmp_path / "annotated"
    output.mkdir()
    (output / "already-done.epub").write_bytes(b"keep")

    def unavailable(_: str | None, *, interactive: bool) -> str:
        assert interactive is False
        raise ValueError("LM Studio is unavailable")

    monkeypatch.setattr(cli, "_choose_model", unavailable)
    assert (
        cli.main(_folder_command(source, output, "--advanced-provider", "lmstudio"))
        == 1
    )

    streams = capsys.readouterr()
    assert "already-done.epub: skipped" in streams.out
    assert "LM Studio is unavailable" in streams.err
    assert "0 completed, 1 skipped, 1 failed" in streams.out
    assert not (output / "next.epub").exists()


def test_folder_requires_exactly_one_input_mode(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit, match="2"):
        cli.main(["annotate", "--output", "out.epub"])
    assert "exactly one EPUB input" in capsys.readouterr().err

    with pytest.raises(SystemExit, match="2"):
        cli.main(
            [
                "annotate",
                "book.epub",
                "--folder",
                "library",
                "--output",
                "out.epub",
            ]
        )
    assert "exactly one EPUB input" in capsys.readouterr().err


def test_single_book_retains_validator_outcome(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "source.epub"
    _source(tmp_path, source.name)
    output = tmp_path / "output.epub"

    def rejected(_: Path) -> None:
        raise cli.ValidationError("validator rejected", "rejected")

    monkeypatch.setattr(cli, "_validate", rejected)
    assert cli.main(["annotate", str(source), "--output", str(output), "--json"]) == 1
    assert _report(capsys)["validator"] == "rejected"


def test_single_book_reports_a_setup_validation_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    source = _source(tmp_path, "source.epub")

    def invalid_profile(_: object) -> object:
        raise cli.ValidationError("profile rejected", "unavailable")

    monkeypatch.setattr(cli, "_profile_from_args", invalid_profile)
    assert (
        cli.main(
            ["annotate", str(source), "--output", str(tmp_path / "out.epub"), "--json"]
        )
        == 1
    )
    result = _report(capsys)
    assert (result["status"], result["validator"]) == ("failed", "unavailable")


def test_folder_with_only_existing_outputs_does_not_select_a_local_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "library"
    source.mkdir()
    _source(source, "already-done.epub")
    output = tmp_path / "annotated"
    output.mkdir()
    (output / "already-done.epub").write_bytes(b"keep")

    def should_not_run(_: str | None, __: bool) -> str:
        raise AssertionError("model selection must not run for skipped books")

    monkeypatch.setattr(cli, "_choose_model", should_not_run)
    assert (
        cli.main(
            _folder_command(
                source,
                output,
                "--json",
                "--advanced-provider",
                "lmstudio",
            )
        )
        == 0
    )
    report = _report(capsys)
    assert (report["completed"], report["skipped"], report["failed"]) == (0, 1, 0)


@pytest.mark.parametrize("overwrite", [False, True])
@pytest.mark.parametrize("kind", ["directory", "symlink", "fifo"])
def test_folder_never_uses_unsafe_output_entries(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    overwrite: bool,
    kind: str,
) -> None:
    source = tmp_path / "library"
    source.mkdir()
    _source(source, "reader.epub")
    output = tmp_path / "annotated"
    output.mkdir()
    collision = output / "reader.epub"
    protected = tmp_path / "protected"
    if kind == "directory":
        collision.mkdir()
    elif kind == "symlink":
        protected.write_bytes(b"protected")
        collision.symlink_to(protected)
    else:
        os.mkfifo(collision)

    options = ["--json", "--dry-run"]
    if overwrite:
        options.append("--overwrite")
    assert cli.main(_folder_command(source, output, *options)) == 1

    report = _report(capsys)
    assert (report["completed"], report["skipped"], report["failed"]) == (0, 0, 1)
    assert _books(report)[0]["error"] == "Output path must be a regular file."
    if kind == "directory":
        assert collision.is_dir()
    elif kind == "symlink":
        assert protected.read_bytes() == b"protected"
    else:
        assert stat.S_ISFIFO(collision.stat().st_mode)


def test_folder_reprocesses_existing_books_and_adds_missing_books(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    _source(source, "first.epub")
    output = tmp_path / "annotated"
    monkeypatch.setattr(cli, "_validate", lambda _: None)
    flags = _folder_command(source, output, "--json", "--reprocess")
    assert cli.main(flags) == 0
    capsys.readouterr()
    first = (output / "first.epub").read_bytes()
    _source(source, "second.epub")
    assert cli.main([*flags, "--dry-run"]) == 0
    dry = _books(_report(capsys))
    assert [(book["reprocessed"], book["matched_previous_hints"]) for book in dry] == [
        (True, 3),
        (False, 0),
    ]
    assert (output / "first.epub").read_bytes() == first
    assert not (output / "second.epub").exists()
    assert cli.main(flags) == 0
    summary = _report(capsys)
    assert (summary["completed"], summary["skipped"], summary["failed"]) == (2, 0, 0)
    assert (output / "second.epub").is_file()
