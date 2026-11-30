"""Locate release-bundled runtime tools without changing source installs."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from shutil import which


def _resource_roots() -> tuple[Path, ...]:
    """Return the possible resource roots for source and PyInstaller installs."""
    roots: list[Path] = []
    bundle_root = getattr(sys, "_MEIPASS", None)
    if isinstance(bundle_root, str):
        roots.append(Path(bundle_root) / "resources")
    if getattr(sys, "frozen", False):
        executable_parent = Path(sys.executable).resolve().parent
        roots.extend(
            (
                executable_parent / "resources",
                executable_parent.parent / "resources",
            )
        )
    return tuple(roots)


def validator_command() -> list[str] | None:
    """Resolve EPUBCheck without shell parsing.

    Release bundles carry a JRE and complete EPUBCheck distribution in
    ``resources``. Source, Homebrew, and container installs use the explicit
    override or the normal executable on ``PATH``.
    """
    override = os.environ.get("GLOSSLEAF_EPUBCHECK_PATH")
    if override:
        return [override]

    for root in _resource_roots():
        epubcheck = root / "epubcheck" / "epubcheck.jar"
        if sys.platform == "win32":
            java = root / "jre" / "bin" / "java.exe"
        else:
            java = root / "jre" / "bin" / "java"
        if epubcheck.is_file() and java.is_file():
            return [str(java), "-jar", str(epubcheck)]

    path_command = which("epubcheck")
    if path_command:
        return [path_command]
    return None
