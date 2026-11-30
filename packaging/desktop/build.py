"""Build one portable Glossleaf archive on its matching native platform."""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from importlib.metadata import distribution
from importlib.resources import files
from pathlib import Path

ROOT = Path(__file__).parents[2]
TARGETS = {
    "darwin-arm64",
    "darwin-amd64",
    "windows-amd64",
    "linux-amd64",
    "linux-arm64",
}
RUNTIME_DISTRIBUTIONS = (
    "charset-normalizer",
    "ftfy",
    "langcodes",
    "locate",
    "lxml",
    "msgpack",
    "pyinstaller",
    "regex",
    "wcwidth",
    "wordfreq",
)


def _required_directory(name: str) -> Path:
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"Set {name} to a prepared runtime directory.")
    directory = Path(value).resolve()
    if not directory.is_dir():
        raise SystemExit(f"{name} is not a directory: {directory}")
    return directory


def _epubcheck_home(directory: Path) -> Path:
    if (directory / "epubcheck.jar").is_file():
        return directory
    matches = sorted(directory.glob("**/epubcheck.jar"))
    if len(matches) != 1:
        raise SystemExit(f"Expected one epubcheck.jar below {directory}.")
    return matches[0].parent


def _copy_runtime(destination: Path) -> None:
    epubcheck = _epubcheck_home(_required_directory("GLOSSLEAF_EPUBCHECK_HOME"))
    java = _required_directory("GLOSSLEAF_JAVA_HOME")
    shutil.copytree(epubcheck, destination / "epubcheck")
    jlink = java / "bin" / ("jlink.exe" if os.name == "nt" else "jlink")
    if not jlink.is_file():
        raise SystemExit(f"GLOSSLEAF_JAVA_HOME must contain jlink: {jlink}")
    _run(
        str(jlink),
        "--add-modules",
        "java.se,jdk.charsets,jdk.localedata,jdk.unsupported,jdk.zipfs",
        "--strip-debug",
        "--no-man-pages",
        "--no-header-files",
        "--compress=2",
        "--output",
        str(destination / "jre"),
    )
    notice = next(
        (
            candidate
            for parent in (epubcheck, *epubcheck.parents)
            for candidate in (parent / "LICENSE.txt", parent / "LICENSE")
            if candidate.is_file()
        ),
        None,
    )
    if notice is None:
        raise SystemExit("EPUBCheck distribution must include a LICENSE file.")
    shutil.copy2(notice, destination / "epubcheck" / "LICENSE.txt")


def _copy_python_notices(destination: Path) -> None:
    """Inventory and retain runtime licence files with their metadata paths."""
    for name in RUNTIME_DISTRIBUTIONS:
        package = distribution(name)
        files = package.files or ()
        notices = [
            file
            for file in files
            if file.name.lower().startswith(("license", "notice", "copying"))
            or "licenses" in {part.lower() for part in file.parts}
        ]
        if not notices:
            raise RuntimeError(f"No licence files found for bundled dependency {name}.")
        for notice in notices:
            source = Path(str(package.locate_file(notice)))
            target = destination / "python" / name / Path(str(notice))
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)


def _copy_cpython_license(destination: Path) -> None:
    """Copy the exact installed interpreter's PSF licence into the archive."""
    stdlib = sysconfig.get_path("stdlib")
    candidates = [] if stdlib is None else [Path(stdlib) / "LICENSE.txt"]
    candidates.extend(
        (
            Path(sys.base_prefix) / "LICENSE.txt",
            Path(sys.base_prefix)
            / "lib"
            / f"python{sys.version_info.major}.{sys.version_info.minor}"
            / "LICENSE.txt",
        )
    )
    source = next((path for path in candidates if path.is_file()), None)
    if source is None:
        version = ".".join(str(value) for value in sys.version_info[:3])
        raise RuntimeError(
            "CPython LICENSE.txt is unavailable; provide the exact "
            f"upstream v{version} license before building a portable archive."
        )
    target = destination / "python" / "cpython" / "LICENSE.txt"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def _wordfreq_data_files() -> tuple[Path, Path]:
    """Return only the English word lists used by Glossleaf."""
    data = files("wordfreq").joinpath("data")
    selected = (
        Path(str(data.joinpath("large_en.msgpack.gz"))),
        Path(str(data.joinpath("small_en.msgpack.gz"))),
    )
    if not all(path.is_file() for path in selected):
        raise RuntimeError("wordfreq English data files are unavailable.")
    return selected


def _run(*args: str) -> None:
    subprocess.run(args, check=True, cwd=ROOT)


def _build_entry(entry: Path, name: str, work: Path) -> Path:
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--name",
        name,
        "--paths",
        "src",
        "--collect-data",
        "glossleaf",
        "--add-data",
        f"{ROOT / 'THIRD_PARTY_NOTICES.md'}{os.pathsep}THIRD_PARTY_NOTICES.md",
        "--distpath",
        str(work / "dist"),
        "--workpath",
        str(work / "work" / name),
        "--specpath",
        str(work / "spec"),
    ]
    for data in _wordfreq_data_files():
        command.extend(["--add-data", f"{data}{os.pathsep}wordfreq/data"])
    command.append(str(entry))
    _run(*command)
    return work / "dist" / name


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", choices=sorted(TARGETS), required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    system = platform.system().lower()
    if not args.target.startswith(system.replace("macos", "darwin")):
        raise SystemExit(
            f"Build {args.target} on its matching native operating system."
        )
    architecture = platform.machine().lower()
    aliases = {
        "amd64": {"amd64", "x86_64"},
        "arm64": {"arm64", "aarch64"},
    }
    target_architecture = args.target.rsplit("-", 1)[1]
    if architecture not in aliases[target_architecture]:
        raise SystemExit(
            f"Build {args.target} on matching native architecture, not {architecture}."
        )
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    extension = ".zip" if args.target.startswith("windows-") else ".tar.gz"
    archive_base = output / f"glossleaf-{args.version}-{args.target}"
    archive = output / f"{archive_base.name}{extension}"
    if archive.exists():
        raise SystemExit(f"Refusing to replace existing archive: {archive}")
    with tempfile.TemporaryDirectory(prefix="glossleaf-desktop-") as temporary:
        work = Path(temporary)
        resources = work / "resources"
        _copy_runtime(resources)
        _copy_python_notices(resources / "licenses")
        _copy_cpython_license(resources / "licenses")
        desktop = _build_entry(
            ROOT / "packaging/desktop/desktop_launcher.py",
            "glossleaf-browser",
            work,
        )
        cli = _build_entry(
            ROOT / "packaging/desktop/cli_launcher.py", "glossleaf", work
        )
        bundle = work / f"glossleaf-{args.version}-{args.target}"
        bundle.mkdir()
        shutil.move(str(desktop), bundle / "browser")
        shutil.move(str(cli), bundle / "cli")
        shutil.move(str(resources), bundle / "resources")
        shutil.copy2(ROOT / "THIRD_PARTY_NOTICES.md", bundle)
        shutil.copy2(ROOT / "LICENSE", bundle)
        if extension == ".zip":
            shutil.make_archive(str(archive_base), "zip", work, bundle.name)
        else:
            shutil.make_archive(str(archive_base), "gztar", work, bundle.name)
    if not archive.is_file():
        raise RuntimeError(f"Archive was not created: {archive}")
    print(archive)


if __name__ == "__main__":
    main()
