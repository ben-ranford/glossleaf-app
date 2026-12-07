"""Command-line entry point and validated publication of annotated EPUBs."""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from copy import copy
from dataclasses import replace
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZipFile

from glossleaf import __version__
from glossleaf.advanced import AdvancedResult, build_provider_dispatch, resolve_advanced
from glossleaf.archive import Book
from glossleaf.lmstudio import list_models
from glossleaf.render import AnnotationPlan, apply_plan, plan_book
from glossleaf.reprocess import prior_hints
from glossleaf.runtime import validator_command
from glossleaf.selection import PROVIDER_LABELS, AdvancedSettings, Profile, load_profile


def _destination(source: Path, output: Path, overwrite: bool) -> None:
    if output.suffix.lower() != ".epub":
        raise ValueError("Output must have an .epub extension.")
    if source.resolve() == output.resolve() or (
        output.exists() and source.samefile(output)
    ):
        raise ValueError("Input and output refer to the same file.")
    if source.is_dir() and output.resolve().is_relative_to(source.resolve()):
        raise ValueError("Choose an output path outside the source EPUB bundle.")
    if output.is_symlink():
        raise ValueError("Choose an output path that is not a symbolic link.")
    if output.exists() and not overwrite:
        raise ValueError(
            "Output already exists. Choose another name or use --overwrite."
        )


class ValidationError(ValueError):
    def __init__(self, message: str, outcome: str) -> None:
        super().__init__(message)
        self.outcome = outcome


def _validate(path: Path, *, timeout: float = 120) -> None:
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("EPUBCheck timeout must be a positive finite number.")
    command = validator_command()
    if command is None:
        raise ValidationError(
            "Install EPUBCheck and put epubcheck on PATH.", "unavailable"
        )
    try:
        result = subprocess.run(
            [*command, str(path)], capture_output=True, timeout=timeout, check=False
        )
    except FileNotFoundError as exc:
        raise ValidationError(
            "Install EPUBCheck and put epubcheck on PATH.", "unavailable"
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise ValidationError(
            f"EPUBCheck timed out after {timeout:g} seconds.", "timeout"
        ) from exc
    if result.returncode:
        # Validator diagnostics can quote the source. Never include them in job logs.
        raise ValidationError(
            f"EPUBCheck rejected the generated file (exit {result.returncode}).",
            "rejected",
        )


def publish(
    book: Book,
    output: Path,
    overwrite: bool,
    *,
    validation_timeout: float | None = None,
    expected_output: os.stat_result | None = None,
) -> bool:
    """Publish only a validated file. Return whether directory sync succeeded."""
    if validation_timeout is not None and (
        not math.isfinite(validation_timeout) or validation_timeout <= 0
    ):
        raise ValueError("EPUBCheck timeout must be a positive finite number.")
    validation_started = time.monotonic() if validation_timeout is not None else None
    with NamedTemporaryFile(
        prefix=".glossleaf-", suffix=".epub", dir=output.parent, delete=False
    ) as temporary:
        staged = Path(temporary.name)
    try:
        with staged.open("wb") as stream:
            with ZipFile(stream, "w") as archive:
                for entry in book.entries.values():
                    archive.writestr(copy(entry.info), entry.data)
            stream.flush()
            os.fsync(stream.fileno())
        # Keep the positional call for existing callers and test patch points.
        if validation_timeout is None:
            _validate(staged)
        else:
            assert validation_started is not None
            remaining = validation_timeout - (time.monotonic() - validation_started)
            if remaining <= 0:
                raise ValidationError(
                    f"EPUBCheck timed out after {validation_timeout:g} seconds.",
                    "timeout",
                )
            _validate(staged, timeout=remaining)
        if expected_output is not None:
            current = output.lstat()
            if (
                not os.path.samestat(current, expected_output)
                or current.st_mtime_ns != expected_output.st_mtime_ns
                or current.st_size != expected_output.st_size
            ):
                raise ValueError("The annotated output changed during reprocessing.")
        if overwrite:
            os.replace(staged, output)
        else:
            # Atomically create the destination. Another job may have won the race.
            os.link(staged, output)
    finally:
        staged.unlink(missing_ok=True)
    try:
        directory = os.open(output.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except OSError:
        # The output is already visible. Report its durability separately.
        return False
    return True


def _advanced_dispatch(
    profile: Profile,
) -> tuple[Callable[[dict[str, object]], str], str]:
    """Build the sole opted-in, budgeted provider route for this conversion."""
    return build_provider_dispatch(AnnotationPlan("", profile, ()))


def _report_progress(completed: int, total: int, retained: int) -> None:
    print(
        json.dumps({"completed": completed, "total": total, "reused_hints": retained}),
        file=sys.stderr,
        flush=True,
    )


def _resolve_advanced(
    book: Book,
    plan: AnnotationPlan,
    *,
    previous: dict[str, str] | None = None,
    progress: bool = False,
) -> AdvancedResult:
    """Resolve an eligible plan only after a caller selected Advanced mode."""
    dispatch, model = _advanced_dispatch(plan.profile)
    return resolve_advanced(
        book,
        plan,
        dispatch=dispatch,
        model=model,
        prior_hints=previous,
        progress=_report_progress if progress else None,
    )


def _choose_model(preferred: str | None, interactive: bool) -> str:
    if preferred and not interactive:
        return preferred
    models = list_models()
    if not models:
        raise ValueError("LM Studio has no chat models. Load a model and try again.")
    print("Available LM Studio models:", file=sys.stderr)
    for number, model in enumerate(models, 1):
        print(f"  {number}. {model}", file=sys.stderr)
    if not interactive:
        raise ValueError("Select an LM Studio model with --model MODEL_ID.")
    default = preferred if preferred in models else None
    prompt = f" [{default}]" if default else ""
    print(
        f"Choose a model by number or ID{prompt}: ", file=sys.stderr, end="", flush=True
    )
    try:
        line = sys.stdin.readline()
    except KeyboardInterrupt:
        line = ""
    if not line:
        raise ValueError("Model selection cancelled.")
    choice = line.strip()
    if not choice and default:
        return default
    if choice in models:
        return choice
    for number, model in enumerate(models, 1):
        if choice == str(number):
            return model
    raise ValueError("Choose a model from the list.")


def _show_models(as_json: bool) -> int:
    try:
        models = list_models()
    except (ValueError, OSError) as exc:
        if as_json:
            print(json.dumps({"error": str(exc)}))
        else:
            print(exc, file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps({"models": models}, ensure_ascii=False))
    elif models:
        print("\n".join(models))
    else:
        print("LM Studio has no chat models.")
    return 0


def _profile_from_args(args: argparse.Namespace) -> Profile:
    """Load and apply command-line reader settings without reading a book."""
    profile = load_profile(args.profile) if args.profile else Profile()
    if (
        args.level
        or args.hint_type
        or args.language
        or args.source_language is not None
    ):
        hint_type = args.hint_type or profile.hint_type
        pronunciation = hint_type == "pronunciation"
        if pronunciation and args.language is not None:
            raise ValueError("Use --source-language for pronunciation.")
        if pronunciation and args.level:
            raise ValueError("--level applies to English vocabulary hints.")
        if not pronunciation and args.source_language is not None:
            raise ValueError("--source-language requires --hint-type pronunciation.")
        source_language = args.source_language
        if pronunciation and source_language is None:
            source_language = profile.source_language
        profile = replace(
            profile,
            schema_version=max(2, profile.schema_version),
            reading_level=(
                None if pronunciation else args.level or profile.reading_level or "A1"
            ),
            hint_type=hint_type,
            language="en" if pronunciation else args.language or profile.language,
            source_language=source_language,
            advanced=None if pronunciation else profile.advanced,
        )
    if args.density or args.placement or args.max_hints is not None:
        profile = replace(
            profile,
            density=args.density or profile.density,
            max_hints=(
                args.max_hints if args.max_hints is not None else profile.max_hints
            ),
            placement=args.placement or profile.placement,
        )
    if (
        args.advanced
        or args.advanced_provider
        or args.colloquialisms
        or args.model is not None
    ):
        if profile.hint_type == "pronunciation":
            raise ValueError("Pronunciation is offline. Remove Advanced options.")
        advanced = profile.advanced or AdvancedSettings()
        provider = args.advanced_provider or advanced.provider
        model = (
            args.model
            if args.model is not None
            else (advanced.model if provider == advanced.provider else None)
        )
        profile = replace(
            profile,
            schema_version=3,
            reading_level=profile.reading_level or "A1",
            advanced=replace(
                advanced,
                enabled=args.advanced
                or advanced.enabled
                or args.advanced_provider == "lmstudio",
                provider=provider,
                model=model,
                colloquialisms=args.colloquialisms or advanced.colloquialisms,
            ),
        )
    return profile


def _select_local_model(
    profile: Profile, args: argparse.Namespace
) -> tuple[Profile, str | None]:
    """Choose one local model before processing one book or a folder."""
    local = profile.advanced
    if (
        local is None
        or not local.enabled
        or local.provider != "lmstudio"
        or args.dry_run
    ):
        return profile, None
    selected = args.model or _choose_model(
        local.model or os.environ.get("GLOSSLEAF_LMSTUDIO_MODEL"),
        interactive=sys.stdin.isatty() and not args.json,
    )
    return replace(profile, advanced=replace(local, model=selected)), selected


def _new_report() -> dict[str, object]:
    return {
        "schema_version": 1,
        "engine_version": __version__,
        "data_version": None,
        "output": None,
        "hints": 0,
        "validator": "not-run",
    }


def _annotate(
    source: Path,
    output: Path,
    args: argparse.Namespace,
    profile: Profile,
    model: str | None,
    *,
    check_destination: bool = True,
) -> dict[str, object]:
    """Run one independent annotation while retaining shared command settings."""
    report = _new_report()
    if model is not None:
        report["model"] = model
    try:
        if check_destination:
            _destination(source, output, args.overwrite or args.reprocess)
        pronunciation = profile.hint_type == "pronunciation"
        book = (
            Book.read(source, pronunciation=True)
            if pronunciation
            else Book.read(source)
        )
        plan = plan_book(book, profile)
        count = len(plan.candidates)
        existing = output.lstat() if args.reprocess and output.exists() else None
        previous = prior_hints(book, output, plan) if existing is not None else None
        if args.reprocess:
            report.update(
                reprocessed=existing is not None,
                matched_previous_hints=len(previous or {}),
                reused_hints=0,
            )
        report.update(
            source_revision=plan.revision,
            profile_version=profile.schema_version,
            data_version=plan.data_version,
        )
        report.update(
            hints=count,
            placement=profile.placement,
            language=plan.profile.effective_language,
        )
        if pronunciation:
            report.update(
                hint_type=profile.hint_type,
                source_language=plan.profile.source_language,
                density=profile.density,
            )
        elif profile.schema_version >= 2:
            report.update(
                hint_type=profile.hint_type,
                target_language=profile.language,
                reading_level=profile.reading_level,
                density=profile.density,
            )
        if profile.max_hints is not None:
            report["max_hints"] = profile.max_hints
        if profile.advanced is not None:
            report.update(
                advanced=profile.advanced.enabled,
                advanced_provider=profile.advanced.provider,
                colloquialisms=profile.advanced.colloquialisms,
            )
        if args.dry_run:
            report["status"] = "dry-run"
        else:
            if (
                profile.advanced is not None
                and profile.advanced.enabled
                and (count or profile.advanced.colloquialisms)
            ):
                if previous is not None or args.progress:
                    advanced_result = _resolve_advanced(
                        book, plan, previous=previous, progress=args.progress
                    )
                else:
                    advanced_result = _resolve_advanced(book, plan)
                if args.reprocess:
                    report["reused_hints"] = advanced_result.retained
                    if (
                        existing is not None
                        and not advanced_result.provider_accepted
                        and not advanced_result.omission_reason_counts.get(
                            "provider_skipped"
                        )
                        and (
                            advanced_result.omission_reason_counts.get(
                                "unavailable_or_invalid"
                            )
                            or advanced_result.fallbacks
                        )
                    ):
                        raise ValueError(
                            "The provider gave no usable decisions. "
                            "The existing EPUB was kept."
                        )
                plan = advanced_result.plan
                count = len(plan.candidates)
                report.update(
                    hints=count,
                    provider_requests=advanced_result.provider_requests,
                    provider_accepted=advanced_result.provider_accepted,
                    local_fallbacks=advanced_result.fallbacks,
                    cache_hits=advanced_result.cache_hits,
                    discoveries=advanced_result.discoveries,
                    skipped=advanced_result.skipped_count,
                    omission_reasons=advanced_result.omission_reason_counts,
                )
            if count or existing is not None:
                apply_plan(book, plan, allow_empty=existing is not None)
                if existing is None:
                    synced = publish(book, output, args.overwrite)
                else:
                    synced = publish(book, output, True, expected_output=existing)
                report.update(
                    status="completed",
                    output=str(output),
                    validator="passed",
                    directory_synced=synced,
                )
            else:
                report["status"] = "no-hints"
    except (ValueError, OSError) as exc:
        report.update(status="failed", error=str(exc))
        if isinstance(exc, ValidationError):
            report["validator"] = exc.outcome
    return report


def _is_epub_bundle(path: Path) -> bool:
    return (
        path.suffix.lower() == ".epub" and (path / "META-INF/container.xml").is_file()
    )


def _folder_books(folder: Path) -> tuple[Path, ...]:
    """List immediate zipped and expanded publications in stable order."""
    return tuple(
        sorted(
            (
                path
                for path in folder.iterdir()
                if path.suffix.lower() == ".epub"
                and not path.is_symlink()
                and (path.is_file() or _is_epub_bundle(path))
            ),
            key=lambda path: (path.name.casefold(), path.name),
        )
    )


def _folder_report(
    input_folder: Path, output_folder: Path, reports: list[dict[str, object]]
) -> dict[str, object]:
    """Summarise independent book reports without retaining book content."""
    completed = sum(
        report["status"] in {"completed", "dry-run", "no-hints"} for report in reports
    )
    skipped = sum(report["status"] == "skipped" for report in reports)
    failed = sum(report["status"] == "failed" for report in reports)
    return {
        "schema_version": 1,
        "engine_version": __version__,
        "input_folder": str(input_folder),
        "output_folder": str(output_folder),
        "status": "failed" if failed else ("no-books" if not reports else "completed"),
        "books": reports,
        "completed": completed,
        "skipped": skipped,
        "failed": failed,
    }


def _annotate_folder(args: argparse.Namespace) -> tuple[dict[str, object], int]:
    """Annotate every direct EPUB and continue after an individual failure."""
    assert args.folder is not None
    input_folder = args.folder
    output_folder = args.output
    reports: list[dict[str, object]] = []
    try:
        if not input_folder.is_dir() or input_folder.is_symlink():
            raise ValueError("Choose a real input folder.")
        if (
            output_folder.exists()
            and output_folder.is_dir()
            and input_folder.samefile(output_folder)
        ) or input_folder.resolve() == output_folder.resolve():
            raise ValueError("Choose an output folder different from the input folder.")
        if output_folder.is_symlink() or (
            output_folder.exists() and not output_folder.is_dir()
        ):
            raise ValueError("Choose a real output folder.")
        if _is_epub_bundle(input_folder):
            raise ValueError("Pass this EPUB bundle as a single book without --folder.")
        sources = _folder_books(input_folder)
        destination = output_folder.resolve()
        if any(
            source.is_dir() and destination.is_relative_to(source.resolve())
            for source in sources
        ):
            raise ValueError("Choose an output folder outside the source EPUB bundles.")
        if not args.dry_run:
            output_folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        profile = _profile_from_args(args)
        model: str | None = None
        selected_model = False
        for source in sources:
            output = output_folder / source.name
            output_exists = output.exists() or output.is_symlink()
            if output_exists and (output.is_symlink() or not output.is_file()):
                reports.append(
                    {
                        "input": str(source),
                        "output": str(output),
                        "status": "failed",
                        "hints": 0,
                        "validator": "not-run",
                        "error": "Output path must be a regular file.",
                    }
                )
                if not args.json:
                    print(f"{source.name}: failed", file=sys.stderr)
                    print("Output path must be a regular file.", file=sys.stderr)
                continue
            if output_exists and not (args.overwrite or args.reprocess):
                reports.append(
                    {
                        "input": str(source),
                        "output": str(output),
                        "status": "skipped",
                        "hints": 0,
                        "validator": "not-run",
                    }
                )
                if not args.json:
                    print(f"{source.name}: skipped")
                continue
            if not selected_model:
                profile, model = _select_local_model(profile, args)
                selected_model = True
            report = _annotate(source, output, args, profile, model)
            reports.append({"input": str(source), **report})
            if not args.json:
                print(f"{source.name}: {report['status']}")
                if report["status"] == "failed":
                    print(report["error"], file=sys.stderr)
        result = _folder_report(input_folder, output_folder, reports)
        return result, int(result["failed"] != 0)
    except (ValueError, OSError) as exc:
        result = _folder_report(input_folder, output_folder, reports)
        failed = sum(report["status"] == "failed" for report in reports)
        result.update(status="failed", failed=failed + 1, error=str(exc))
        return result, 1


def _print_report(report: dict[str, object], as_json: bool) -> None:
    if as_json:
        print(json.dumps(report, ensure_ascii=False))
    elif report["status"] == "failed":
        print(report["error"], file=sys.stderr)
    else:
        unit = "hint" if report["hints"] == 1 else "hints"
        print(f"{report['status']}: {report['hints']} {unit}")
        if report["output"]:
            print(report["output"])


def _print_folder_report(report: dict[str, object], as_json: bool) -> None:
    if as_json:
        print(json.dumps(report, ensure_ascii=False))
        return
    if report["status"] == "failed" and not report["books"]:
        print(report["error"], file=sys.stderr)
        return
    if report["status"] == "failed" and "error" in report:
        print(report["error"], file=sys.stderr)
    if report["status"] == "no-books":
        print("No EPUB files found.")
        return
    print(
        f"{report['completed']} completed, {report['skipped']} skipped, "
        f"{report['failed']} failed"
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="glossleaf")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    models = commands.add_parser(
        "models", help="List the chat models available in LM Studio."
    )
    models.add_argument("--json", action="store_true")
    annotate = commands.add_parser(
        "annotate", help="Add vocabulary or pronunciation hints to a copy of an EPUB."
    )
    annotate.add_argument("input", type=Path, nargs="?")
    annotate.add_argument(
        "--folder", type=Path, help="Annotate direct EPUBs in a folder."
    )
    annotate.add_argument("--output", type=Path, required=True)
    annotate.add_argument("--profile", type=Path)
    annotate.add_argument(
        "--level",
        choices=("A1", "A2", "B1", "B2", "C1", "C2"),
        help="English reading level",
    )
    annotate.add_argument(
        "--hint-type",
        choices=("define", "translate", "pronunciation"),
        help="English definition, translation, or romanized pronunciation",
    )
    annotate.add_argument("--language", help="Target language tag for translations")
    annotate.add_argument(
        "--source-language",
        help="Pronunciation source language (zh or ko). Defaults to EPUB metadata.",
    )
    annotate.add_argument(
        "--density",
        choices=("unlimited", "sparse", "standard", "dense"),
        help="Set hint spacing. The default is unlimited unless a profile sets it.",
    )
    annotate.add_argument(
        "--max-hints",
        type=int,
        help="Maximum hint placements per book (default: unlimited).",
    )
    annotate.add_argument("--placement", choices=("above", "beside"))
    annotate.add_argument(
        "--advanced", action="store_true", help="Opt in to configured Advanced hints."
    )
    annotate.add_argument("--advanced-provider", choices=PROVIDER_LABELS)
    annotate.add_argument(
        "--colloquialisms", action="store_true", help="Also find eligible idioms."
    )
    annotate.add_argument("--model", help="LM Studio model ID to use for this book.")
    annotate.add_argument("--dry-run", action="store_true")
    writes = annotate.add_mutually_exclusive_group()
    writes.add_argument(
        "--overwrite",
        action="store_true",
        help="Rebuild an output from the original EPUB.",
    )
    writes.add_argument(
        "--reprocess",
        action="store_true",
        help="Amend existing Glossleaf copies and create missing outputs.",
    )
    annotate.add_argument(
        "--progress",
        action="store_true",
        help="Write Advanced-mode progress as JSON lines to standard error.",
    )
    annotate.add_argument(
        "--json", action="store_true", help="Print a versioned JSON report."
    )
    args = parser.parse_args(argv)
    if args.command == "models":
        return _show_models(args.json)

    if (args.input is None) == (args.folder is None):
        parser.error("provide exactly one EPUB input or --folder INPUT_FOLDER")
    if args.folder is not None:
        folder_report, result = _annotate_folder(args)
        _print_folder_report(folder_report, args.json)
        return result

    assert args.input is not None
    report = _new_report()
    try:
        _destination(args.input, args.output, args.overwrite or args.reprocess)
        profile, model = _select_local_model(_profile_from_args(args), args)
        report = _annotate(
            args.input, args.output, args, profile, model, check_destination=False
        )
    except (ValueError, OSError) as exc:
        report.update(status="failed", error=str(exc))
        if isinstance(exc, ValidationError):
            report["validator"] = exc.outcome
    _print_report(report, args.json)
    return int(report["status"] == "failed")
