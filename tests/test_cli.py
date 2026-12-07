import base64
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest

from glossleaf import cli
from glossleaf.advanced import AdvancedResult, _operator_integer
from glossleaf.archive import Book
from glossleaf.render import AnnotationPlan
from glossleaf.selection import AdvancedSettings, Profile

GENERATOR = Path(__file__).parent / "fixtures/rendering/build_fixture.py"


@pytest.fixture
def source(tmp_path: Path) -> Path:
    path = tmp_path / "input.epub"
    subprocess.run(
        [sys.executable, str(GENERATOR), "--plain", "--output", str(path)], check=True
    )
    return path


def command(src: Path, dest: Path, *options: str) -> list[str]:
    return ["annotate", str(src), "--output", str(dest), *options]


@pytest.mark.parametrize("placement", ["above", "beside"])
def test_installed_command(source: Path, tmp_path: Path, placement: str) -> None:
    output = tmp_path / f"{placement}.epub"
    profile = tmp_path / "reader.toml"
    profile.write_text(f'placement = "{placement}"\n')
    digest = sha256(source.read_bytes()).digest()
    args = command(source, output, "--json", "--profile", str(profile))
    report = json.loads(subprocess.check_output(["glossleaf", *args], text=True))
    assert report["schema_version"] == 1
    assert report["hints"] > 0
    assert (report["status"], report["validator"]) == ("completed", "passed")
    assert sha256(source.read_bytes()).digest() == digest
    with ZipFile(output) as book:
        chapter = book.read("control.xhtml")
        assert (b"<ruby>" if placement == "above" else b"glossleaf-hint") in chapter
    assert cli.main(command(output, tmp_path / "next.epub")) == 1
    assert cli.main(args) == 1
    assert cli.main([*args, "--overwrite"]) == 0


def test_no_hints_or_dry_run(
    source: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "out.epub"
    args = command(source, output)
    assert cli.main([*args, "--dry-run"]) == 0
    assert "dry-run" in capsys.readouterr().out
    profile = tmp_path / "known.toml"
    profile.write_text('known_words = ["eddy", "silt", "slackened", "slacken"]')
    assert cli.main([*args, "--profile", str(profile), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "no-hints"
    assert not output.exists()


def test_cli_overrides_saved_hint_limits(
    source: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    profile = tmp_path / "limited.toml"
    profile.write_text('density = "sparse"\nmax_hints = 2\n')
    args = command(
        source, tmp_path / "out.epub", "--profile", str(profile), "--dry-run", "--json"
    )
    for options, expected in (
        ([], (1, 2)),
        (["--density", "unlimited"], (2, 2)),
        (["--density", "unlimited", "--max-hints", "3"], (3, 3)),
    ):
        assert cli.main([*args, *options]) == 0
        report = json.loads(capsys.readouterr().out)
        assert (report["hints"], report["max_hints"]) == expected
    assert cli.main([*args, "--max-hints", "0"]) == 1
    assert "positive integer" in capsys.readouterr().out


@pytest.fixture
def mandarin_source(source: Path, tmp_path: Path) -> Path:
    path = tmp_path / "mandarin.epub"
    with ZipFile(source) as original, ZipFile(path, "w") as localized:
        for info in original.infolist():
            content = original.read(info)
            if info.filename == "book.opf":
                content = content.replace(
                    b">en</dc:language>", b">zh-Hans</dc:language>"
                )
            elif info.filename == "control.xhtml":
                content = content.replace(b'lang="en"', b'lang="zh-Hans"')
                content = content.split(b"<body>", 1)[0] + (
                    "<body><p>你好。</p></body></html>".encode()
                )
            localized.writestr(info, content)
    return path


@pytest.mark.parametrize("placement", ["above", "beside"])
def test_pronunciation_amendment(
    mandarin_source: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    placement: str,
) -> None:
    output = tmp_path / "pronounced.epub"
    profile = tmp_path / "saved-reader.toml"
    profile.write_text(
        'schema_version = 3\nreading_level = "B2"\n'
        'hint_type = "translate"\nlanguage = "zh-Hans"\n'
        '[advanced]\nenabled = true\nprovider = "lmstudio"\n'
    )
    monkeypatch.setattr(
        cli, "_choose_model", lambda *_args, **_kwargs: pytest.fail("offline mode")
    )
    original = mandarin_source.read_bytes()
    args = command(
        mandarin_source,
        output,
        "--profile",
        str(profile),
        "--hint-type",
        "pronunciation",
        "--placement",
        placement,
        "--json",
    )
    assert cli.main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert (report["status"], report["validator"]) == ("completed", "passed")
    assert report["source_language"] == "zh"
    assert report["language"] == "zh-Latn-pinyin"
    assert report["hint_type"] == "pronunciation"
    assert "reading_level" not in report
    assert "target_language" not in report
    with ZipFile(output) as book:
        chapter = book.read("control.xhtml").decode()
    assert "nǐ" in chapter and "hǎo" in chapter
    assert ("<ruby>" if placement == "above" else "glossleaf-hint") in chapter

    assert cli.main([*args, "--reprocess", "--source-language", "cmn"]) == 0
    amended = json.loads(capsys.readouterr().out)
    assert amended["status"] == "completed"
    assert amended["reprocessed"] is True
    assert amended["matched_previous_hints"] == report["hints"]
    assert mandarin_source.read_bytes() == original


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (["--source-language", "zh"], "requires --hint-type pronunciation"),
        (["--hint-type", "pronunciation", "--level", "B1"], "English vocabulary hints"),
        (["--hint-type", "pronunciation", "--language", "en"], "Use --source-language"),
        (["--hint-type", "pronunciation", "--advanced"], "Pronunciation is offline"),
    ],
)
def test_rejects_conflicting_pronunciation_options(
    source: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    options: list[str],
    message: str,
) -> None:
    output = tmp_path / "out.epub"
    assert cli.main(command(source, output, *options)) == 1
    assert message in capsys.readouterr().err
    assert not output.exists()


def test_reports_levelled_profile_data_version(source: Path, tmp_path: Path) -> None:
    output = tmp_path / "levelled.epub"
    profile = tmp_path / "reader.toml"
    profile.write_text('schema_version = 2\nreading_level = "A1"\ndensity = "dense"\n')

    report = json.loads(
        subprocess.check_output(
            [
                "glossleaf",
                *command(source, output, "--json", "--profile", str(profile)),
            ],
            text=True,
        )
    )

    assert (report["profile_version"], report["data_version"]) == (2, 3)


def test_paths(source: Path, tmp_path: Path) -> None:
    alias = tmp_path / "alias.epub"
    os.link(source, alias)
    assert cli.main(command(source, alias, "--overwrite")) == 1
    assert cli.main(command(source, source, "--overwrite")) == 1
    assert cli.main(command(source, tmp_path / "other.zip")) == 1
    link = tmp_path / "dangling.epub"
    link.symlink_to(tmp_path / "missing")
    assert cli.main(command(source, link, "--overwrite")) == 1


@pytest.mark.parametrize("failure", ["missing", "timeout", "rejected"])
def test_validator_failure_preserves_prior_output(
    source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    def fail(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        if failure == "missing":
            raise FileNotFoundError
        if failure == "timeout":
            raise subprocess.TimeoutExpired("epubcheck", 120)
        return subprocess.CompletedProcess(["epubcheck"], 1)

    monkeypatch.setattr(subprocess, "run", fail)
    output = tmp_path / "existing.epub"
    output.write_bytes(b"previous")
    assert cli.main(command(source, output, "--overwrite", "--json")) == 1
    assert output.read_bytes() == b"previous"
    assert not list(tmp_path.glob(".glossleaf-*"))


def test_publish_race(
    source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "concurrent.epub"

    def other_job_wins(_: Path) -> None:
        output.write_bytes(b"winner")

    monkeypatch.setattr(cli, "_validate", other_job_wins)
    assert cli.main(command(source, output)) == 1
    assert output.read_bytes() == b"winner"
    assert not list(tmp_path.glob(".glossleaf-*"))


def test_publish_passes_an_explicit_validation_timeout(
    source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "timed.epub"
    observed: list[float] = []
    clock = iter([100.0, 101.5])

    def validate(_: Path, *, timeout: float = 120) -> None:
        observed.append(timeout)

    monkeypatch.setattr(cli, "_validate", validate)
    monkeypatch.setattr(time, "monotonic", lambda: next(clock))
    assert cli.publish(
        Book.read(source), output, overwrite=False, validation_timeout=8.5
    )
    assert observed == [7.0]


def test_publish_rejects_a_validation_budget_exhausted_while_staging(
    source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = iter([100.0, 102.0])
    monkeypatch.setattr(time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(
        cli, "_validate", lambda _: pytest.fail("validation must not start")
    )

    with pytest.raises(cli.ValidationError, match="timed out after 1 seconds") as error:
        cli.publish(
            Book.read(source),
            tmp_path / "timed.epub",
            overwrite=False,
            validation_timeout=1,
        )

    assert error.value.outcome == "timeout"


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan")])
def test_publish_rejects_invalid_validation_timeout(
    source: Path, tmp_path: Path, timeout: float
) -> None:
    with pytest.raises(ValueError, match="positive finite"):
        cli.publish(
            Book.read(source),
            tmp_path / "timed.epub",
            overwrite=False,
            validation_timeout=timeout,
        )


def test_sync_failures(
    source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "out.epub"

    def fail(_: int) -> None:
        raise OSError("sync failed")

    monkeypatch.setattr(os, "fsync", fail)
    assert cli.main(command(source, output)) == 1
    assert not output.exists()

    def fail_after_validation(_: Path) -> None:
        monkeypatch.setattr(os, "fsync", fail)

    monkeypatch.undo()
    monkeypatch.setattr(cli, "_validate", fail_after_validation)
    assert cli.main(command(source, output)) == 0
    assert output.is_file()


def test_preserves_cover_styles_and_reading_order(source: Path, tmp_path: Path) -> None:
    # Original 1x1 PNG, embedded locally so the test never downloads an asset.
    cover = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8"
        "/x8AAwMCAO+jhmQAAAAASUVORK5CYII="
    )
    styled = tmp_path / "illustrated.epub"
    with ZipFile(source) as original, ZipFile(styled, "w") as fixture:
        for info in original.infolist():
            data = original.read(info)
            if info.filename == "book.opf":
                data = data.replace(
                    b"</manifest>",
                    b'<item id="cover" href="cover.png" media-type="image/png" '
                    b'properties="cover-image"/>'
                    b'<item id="css" href="style.css" media-type="text/css"/>'
                    b"</manifest>",
                )
            if info.filename == "control.xhtml":
                data = data.replace(
                    b"</head>", b'<link rel="stylesheet" href="style.css"/></head>'
                )
            fixture.writestr(info, data)
        fixture.writestr("cover.png", cover)
        fixture.writestr("style.css", "p { text-indent: 1em; }")
    output = tmp_path / "illustrated-annotated.epub"
    assert cli.main(command(styled, output)) == 0
    with ZipFile(styled) as before, ZipFile(output) as after:
        assert before.namelist() == after.namelist()
        for path in ("cover.png", "style.css", "nav.xhtml"):
            assert after.read(path) == before.read(path)
        assert b'href="style.css"' in after.read("control.xhtml")
        tree = ElementTree.fromstring(after.read("book.opf"))
        assert [node.get("idref") for node in tree.findall(".//{*}itemref")] == [
            "control"
        ]
        assert tree.find(".//{*}item[@properties='cover-image']") is not None


def test_cli_language_overrides_preserve_profile(
    source: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    profile = tmp_path / "reader.toml"
    original = (
        'schema_version = 2\nreading_level = "B1"\nplacement = "beside"\n'
        'language = "ar"\nhint_type = "translate"\n'
    )
    profile.write_text(original)
    args = command(
        source,
        tmp_path / "copy.epub",
        "--json",
        "--dry-run",
        "--profile",
        str(profile),
        "--level",
        "A1",
        "--density",
        "dense",
    )
    assert cli.main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert (
        result["reading_level"],
        result["density"],
        result["language"],
        result["placement"],
    ) == ("A1", "dense", "ar", "beside")
    assert (
        cli.main(
            [*args, "--hint-type", "define", "--language", "es", "--placement", "above"]
        )
        == 0
    )
    result = json.loads(capsys.readouterr().out)
    assert (
        result["hint_type"],
        result["language"],
        result["target_language"],
        result["placement"],
    ) == ("define", "en", "es", "above")
    assert profile.read_text() == original
    assert (
        cli.main(
            command(
                source,
                tmp_path / "copy.epub",
                "--json",
                "--dry-run",
                "--hint-type",
                "translate",
                "--language",
                "es",
            )
        )
        == 0
    )
    result = json.loads(capsys.readouterr().out)
    assert result["reading_level"] == "A1" and result["hints"] > 0


def test_cli_only_resolves_advanced_hints_for_a_real_conversion(
    source: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    profile = tmp_path / "advanced.toml"
    profile.write_text(
        'schema_version = 3\nreading_level = "A1"\n'
        '[advanced]\nenabled = true\nprovider = "foundry"\n'
    )
    calls = 0

    def resolve(book: Book, plan: AnnotationPlan) -> AdvancedResult:
        nonlocal calls
        calls += 1
        assert book.entries
        assert plan.candidates
        candidate = plan.candidates[0]
        resolved = replace(candidate, hint=replace(candidate.hint, text="short hint"))
        return AdvancedResult(
            replace(plan, candidates=(resolved,)), 1, 0, 1, 1, 0, 0, 0
        )

    monkeypatch.setattr(cli, "_resolve_advanced", resolve)
    args = command(
        source,
        tmp_path / "advanced.epub",
        "--profile",
        str(profile),
        "--json",
    )
    assert cli.main([*args, "--dry-run"]) == 0
    assert calls == 0
    assert json.loads(capsys.readouterr().out)["advanced"] is True
    monkeypatch.setattr(cli, "publish", lambda *args: True)
    assert cli.main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert calls == 1
    assert (result["provider_requests"], result["provider_accepted"]) == (1, 1)
    assert result["omission_reasons"] == {}


def test_cli_discovers_idioms_without_local_candidates(
    source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = 0

    def resolve(book: Book, plan: AnnotationPlan) -> AdvancedResult:
        nonlocal calls
        calls += 1
        assert not plan.candidates
        return AdvancedResult(plan, 0, 0, 0, 0, 0, 0, 0)

    monkeypatch.setattr(cli, "_resolve_advanced", resolve)
    known = tmp_path / "known.toml"
    known.write_text(
        'schema_version = 3\nreading_level = "C2"\n'
        'known_words = ["mae", "buckle"]\n'
        "[advanced]\nenabled = true\ncolloquialisms = true\n"
    )
    assert (
        cli.main(command(source, tmp_path / "out.epub", "--profile", str(known))) == 0
    )
    assert calls == 1


def test_cli_advanced_option_promotes_a_legacy_profile_to_levelled_schema(
    source: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        cli.main(
            command(
                source,
                tmp_path / "out.epub",
                "--advanced",
                "--advanced-provider",
                "foundry",
                "--dry-run",
                "--json",
            )
        )
        == 0
    )
    result = json.loads(capsys.readouterr().out)
    assert (result["profile_version"], result["reading_level"]) == (3, "A1")


def test_cli_accepts_lmstudio_as_an_advanced_provider(
    source: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        cli.main(
            command(
                source,
                tmp_path / "out.epub",
                "--advanced",
                "--advanced-provider",
                "lmstudio",
                "--dry-run",
                "--json",
            )
        )
        == 0
    )
    result = json.loads(capsys.readouterr().out)
    assert result["advanced_provider"] == "lmstudio"


def test_operator_routes_are_bounded_and_do_not_send_during_setup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for prefix in ("GLOSSLEAF_OPENROUTER", "GLOSSLEAF_FOUNDRY"):
        monkeypatch.setenv(f"{prefix}_OUTPUT_TOKENS", "12")
        monkeypatch.setenv(f"{prefix}_INPUT_NANOUSD_PER_TOKEN", "1")
        monkeypatch.setenv(f"{prefix}_OUTPUT_NANOUSD_PER_TOKEN", "2")
        monkeypatch.setenv(f"{prefix}_NANOUSD_PER_REQUEST", "3")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("GLOSSLEAF_OPENROUTER_MODEL", "vendor/model")
    monkeypatch.setenv("GLOSSLEAF_OPENROUTER_PROVIDER", "vendor")
    profile = Profile(
        schema_version=3,
        reading_level="A1",
        advanced=AdvancedSettings(enabled=True),
    )
    _, model = cli._advanced_dispatch(profile)
    assert model == "vendor/model"

    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://example.test")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("GLOSSLEAF_AZURE_DEPLOYMENT", "deployment")
    _, deployment = cli._advanced_dispatch(
        replace(profile, advanced=AdvancedSettings(enabled=True, provider="foundry"))
    )
    assert deployment == "deployment"


def test_operator_bounds_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="not enabled"):
        cli._advanced_dispatch(Profile())
    with pytest.raises(ValueError, match="GLOSSLEAF_OPENROUTER_OUTPUT_TOKENS"):
        _operator_integer("GLOSSLEAF_OPENROUTER_OUTPUT_TOKENS")
    monkeypatch.setenv("GLOSSLEAF_OPENROUTER_OUTPUT_TOKENS", "not-a-number")
    with pytest.raises(ValueError, match="integer"):
        _operator_integer("GLOSSLEAF_OPENROUTER_OUTPUT_TOKENS")
    monkeypatch.setenv("GLOSSLEAF_OPENROUTER_OUTPUT_TOKENS", "0")
    with pytest.raises(ValueError, match="at least"):
        _operator_integer("GLOSSLEAF_OPENROUTER_OUTPUT_TOKENS")


def test_model_listing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "list_models", lambda: ("first", "second"))
    assert cli.main(["models"]) == 0
    assert capsys.readouterr().out.splitlines() == ["first", "second"]
    assert cli.main(["models", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"models": ["first", "second"]}
    monkeypatch.setattr(cli, "list_models", tuple)
    assert cli.main(["models"]) == 0
    assert "no chat models" in capsys.readouterr().out
    with pytest.raises(ValueError, match="no chat models"):
        cli._choose_model(None, True)

    def offline() -> tuple[str, ...]:
        raise OSError("local server offline")

    monkeypatch.setattr(cli, "list_models", offline)
    assert cli.main(["models"]) == 1
    assert "offline" in capsys.readouterr().err
    assert cli.main(["models", "--json"]) == 1
    assert json.loads(capsys.readouterr().out) == {"error": "local server offline"}


@pytest.mark.parametrize(
    ("line", "expected"), [("2\n", "second"), ("first\n", "first"), ("\n", "second")]
)
def test_interactive_local_model_choice(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    line: str,
    expected: str,
) -> None:
    from io import StringIO

    monkeypatch.setattr(cli, "list_models", lambda: ("first", "second"))
    monkeypatch.setattr(sys, "stdin", StringIO(line))
    assert cli._choose_model("second", True) == expected
    assert "1. first\n  2. second" in capsys.readouterr().err


def test_unavailable_model_choices(monkeypatch: pytest.MonkeyPatch) -> None:
    from io import StringIO

    monkeypatch.setattr(cli, "list_models", lambda: ("first", "second"))
    assert cli._choose_model("batch", False) == "batch"
    with pytest.raises(ValueError, match="--model"):
        cli._choose_model(None, False)
    for line, message in [
        ("3\n", "from the list"),
        ("\n", "from the list"),
        ("", "cancelled"),
    ]:
        monkeypatch.setattr(sys, "stdin", StringIO(line))
        with pytest.raises(ValueError, match=message):
            cli._choose_model("missing", True)

    class Interrupted:
        def readline(self) -> str:
            raise KeyboardInterrupt

    monkeypatch.setattr(sys, "stdin", Interrupted())
    with pytest.raises(ValueError, match="cancelled"):
        cli._choose_model(None, True)


def test_lmstudio_profile_picks_before_reading_book(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    profile = tmp_path / "profile.toml"
    profile.write_text(
        'schema_version = 3\nreading_level = "B1"\n'
        '[advanced]\nenabled = true\nprovider = "lmstudio"\n'
    )
    args = command(
        tmp_path / "missing.epub",
        tmp_path / "out.epub",
        "--profile",
        str(profile),
        "--json",
    )
    monkeypatch.setattr(cli, "list_models", lambda: ("discovered",))
    monkeypatch.delenv("GLOSSLEAF_LMSTUDIO_MODEL", raising=False)
    assert cli.main(args) == 1
    streams = capsys.readouterr()
    assert "--model" in json.loads(streams.out)["error"]
    assert "discovered" in streams.err
    assert cli.main([*args, "--model", "chosen"]) == 1
    streams = capsys.readouterr()
    assert json.loads(streams.out)["model"] == "chosen"
    assert streams.err == ""
    monkeypatch.setenv("GLOSSLEAF_LMSTUDIO_MODEL", "default")
    assert cli.main(args) == 1
    assert json.loads(capsys.readouterr().out)["model"] == "default"


def test_local_provider_flag_opens_menu_without_an_advanced_flag(
    source: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from io import StringIO

    class Terminal(StringIO):
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(sys, "stdin", Terminal("2\n"))
    monkeypatch.setattr(cli, "list_models", lambda: ("first", "selected"))
    seen: list[str] = []

    def dispatch(profile: Profile) -> tuple[Callable[[dict[str, object]], str], str]:
        assert profile.advanced is not None and profile.advanced.enabled
        assert profile.advanced.provider == "lmstudio" and profile.advanced.model
        seen.append(profile.advanced.model)
        return (
            lambda _: '{"records":[{"id":"w1","gloss":"turning water","skip":false}]}',
            profile.advanced.model,
        )

    monkeypatch.setattr(cli, "_advanced_dispatch", dispatch)
    output = tmp_path / "selected.epub"
    assert cli.main(command(source, output, "--advanced-provider", "lmstudio")) == 0
    streams = capsys.readouterr()
    assert seen == ["selected"] and "1. first" in streams.err and output.is_file()


def test_reprocess_clears_old_hints_and_preserves_the_original(
    source: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    original = source.read_bytes()
    output = tmp_path / "reader.epub"
    flags = command(source, output, "--reprocess", "--json")
    assert cli.main(flags) == 0
    assert not json.loads(capsys.readouterr().out)["reprocessed"]
    known = tmp_path / "known.toml"
    known.write_text('known_words = ["eddy", "silt", "slacken", "slackened"]')
    assert cli.main([*flags, "--profile", str(known)]) == 0
    cleared = json.loads(capsys.readouterr().out)
    assert (cleared["hints"], cleared["validator"], cleared["reprocessed"]) == (
        0,
        "passed",
        True,
    )
    with ZipFile(output) as archive:
        assert b"<ruby>" not in archive.read("control.xhtml")
    assert cli.main(flags) == 0
    assert json.loads(capsys.readouterr().out)["hints"] == 3
    assert source.read_bytes() == original


def test_reprocess_keeps_concurrent_changes(
    source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "reader.epub"
    output.write_bytes(b"previous")
    initial = output.stat()
    monkeypatch.setattr(
        cli,
        "_validate",
        lambda _: output.write_bytes(b"newer EPUB from another writer"),
    )
    with pytest.raises(ValueError, match="changed during reprocessing"):
        cli.publish(Book.read(source), output, True, expected_output=initial)
    assert output.read_bytes() == b"newer EPUB from another writer"


def test_reprocess_keeps_output_when_provider_cannot_review(
    source: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    output = tmp_path / "reader.epub"
    base = command(source, output, "--json", "--reprocess")
    assert cli.main(base) == 0
    capsys.readouterr()
    before = output.read_bytes()

    def resolve(book: Book, plan: AnnotationPlan, **kwargs: object) -> AdvancedResult:
        assert kwargs["previous"]
        return AdvancedResult(
            plan, 0, 1, 2, 0, 0, 0, 0, (("unavailable_or_invalid", 1),)
        )

    monkeypatch.setattr(cli, "_resolve_advanced", resolve)
    assert (
        cli.main(
            [
                *base,
                "--level",
                "A1",
                "--advanced-provider",
                "lmstudio",
                "--model",
                "fixture",
                "--progress",
            ]
        )
        == 1
    )
    assert "no usable decisions" in json.loads(capsys.readouterr().out)["error"]
    assert output.read_bytes() == before
    cli._report_progress(1, 3, 5)
    assert json.loads(capsys.readouterr().err) == {
        "completed": 1,
        "total": 3,
        "reused_hints": 5,
    }


def test_cli_reports_reuse_and_progress_for_a_model_assisted_amendment(
    source: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    output = tmp_path / "reader.epub"
    base = command(source, output, "--json", "--reprocess")
    monkeypatch.setattr(cli, "_validate", lambda _: None)
    assert cli.main(base) == 0
    capsys.readouterr()

    def dispatch(payload: dict[str, object]) -> str:
        terms = payload["terms"]
        assert isinstance(terms, list)
        return json.dumps(
            {
                "records": [
                    {"id": term["id"], "gloss": None, "skip": True} for term in terms
                ]
            }
        )

    monkeypatch.setattr(cli, "_advanced_dispatch", lambda _: (dispatch, "test-model"))
    assert (
        cli.main(
            [
                *base,
                "--level",
                "A1",
                "--advanced-provider",
                "lmstudio",
                "--model",
                "test-model",
                "--progress",
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    report = json.loads(captured.out)
    assert report["reused_hints"] == 3
    assert report["provider_requests"] > 0
    assert report["omission_reasons"]["provider_skipped"] > 0
    progress = [json.loads(line) for line in captured.err.splitlines()]
    assert progress[-1]["completed"] == progress[-1]["total"]
    assert progress[-1]["reused_hints"] == report["reused_hints"]
