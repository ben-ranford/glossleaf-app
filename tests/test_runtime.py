import sys
from pathlib import Path

import pytest

from glossleaf import runtime


def test_validator_prefers_explicit_command(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GLOSSLEAF_EPUBCHECK_PATH", "/tools/epubcheck")
    assert runtime.validator_command() == ["/tools/epubcheck"]


def test_validator_uses_path_after_bundled_roots_are_exhausted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GLOSSLEAF_EPUBCHECK_PATH", raising=False)
    monkeypatch.setattr(runtime, "_resource_roots", lambda: (Path("/missing"),))
    monkeypatch.setattr(runtime, "which", lambda _: "/usr/local/bin/epubcheck")
    assert runtime.validator_command() == ["/usr/local/bin/epubcheck"]


def test_validator_uses_bundled_java_and_jar(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = tmp_path / "resources"
    java = root / "jre/bin/java"
    jar = root / "epubcheck/epubcheck.jar"
    java.parent.mkdir(parents=True)
    jar.parent.mkdir(parents=True)
    java.touch()
    jar.touch()
    monkeypatch.delenv("GLOSSLEAF_EPUBCHECK_PATH", raising=False)
    monkeypatch.setattr(runtime, "_resource_roots", lambda: (root,))
    assert runtime.validator_command() == [str(java), "-jar", str(jar)]


def test_resource_roots_include_frozen_bundle_and_shared_resources(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    executable = tmp_path / "browser" / "glossleaf-browser"
    executable.parent.mkdir()
    executable.touch()
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "frozen"), raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(executable))
    assert runtime._resource_roots() == (
        tmp_path / "frozen" / "resources",
        tmp_path / "browser" / "resources",
        tmp_path / "resources",
    )


def test_validator_uses_windows_bundled_java(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = tmp_path / "resources"
    java = root / "jre/bin/java.exe"
    jar = root / "epubcheck/epubcheck.jar"
    java.parent.mkdir(parents=True)
    jar.parent.mkdir(parents=True)
    java.touch()
    jar.touch()
    monkeypatch.delenv("GLOSSLEAF_EPUBCHECK_PATH", raising=False)
    monkeypatch.setattr(runtime, "_resource_roots", lambda: (root,))
    monkeypatch.setattr(sys, "platform", "win32")
    assert runtime.validator_command() == [str(java), "-jar", str(jar)]


def test_validator_returns_none_when_no_command_is_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GLOSSLEAF_EPUBCHECK_PATH", raising=False)
    monkeypatch.setattr(runtime, "_resource_roots", lambda: ())
    monkeypatch.setattr(runtime, "which", lambda _: None)
    assert runtime.validator_command() is None
