import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]


def run_gate(
    xml: Path, source_root: Path, minimum: str = "98"
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "scripts/check_package_coverage.py",
            str(xml),
            "--minimum",
            minimum,
            "--source-root",
            str(source_root),
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )


def make_source_root(tmp_path: Path, *modules: str) -> Path:
    source_root = tmp_path / "src"
    for module in modules:
        path = source_root / module
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")
    return source_root


def xml_for(*classes: str) -> str:
    return (
        '<coverage><packages><package name="glossleaf"><classes>'
        + "".join(classes)
        + "</classes></package></packages></coverage>"
    )


def test_module_gate_accepts_line_and_branch_coverage_strictly_above_floor(
    tmp_path: Path,
) -> None:
    source_root = make_source_root(tmp_path, "glossleaf/__init__.py")
    report = tmp_path / "coverage.xml"
    report.write_text(
        xml_for(
            '<class filename="glossleaf/__init__.py"><lines>'
            '<line number="1" hits="1" branch="true" '
            'condition-coverage="99% (99/100)" />'
            "</lines></class>"
        )
    )
    assert run_gate(report, source_root).returncode == 0


def test_module_gate_rejects_coverage_exactly_at_floor(tmp_path: Path) -> None:
    source_root = make_source_root(tmp_path, "glossleaf/__init__.py")
    report = tmp_path / "coverage.xml"
    report.write_text(
        xml_for(
            '<class filename="glossleaf/__init__.py"><lines>'
            '<line number="1" hits="1" branch="true" '
            'condition-coverage="98% (49/50)" />'
            "</lines></class>"
        )
    )
    result = run_gate(report, source_root)
    assert result.returncode == 1
    assert "branch 98.00%" in result.stdout
    assert "must be > 98%" in result.stdout


def test_module_gate_rejects_a_module_when_global_branch_coverage_passes(
    tmp_path: Path,
) -> None:
    source_root = make_source_root(
        tmp_path,
        "glossleaf/__init__.py",
        "glossleaf/well_covered.py",
    )
    report = tmp_path / "coverage.xml"
    report.write_text(
        xml_for(
            '<class filename="glossleaf/__init__.py"><lines>'
            '<line number="1" hits="1" branch="true" '
            'condition-coverage="98% (49/50)" />'
            "</lines></class>",
            '<class filename="glossleaf/well_covered.py"><lines>'
            '<line number="1" hits="1" branch="true" '
            'condition-coverage="100% (1000/1000)" />'
            "</lines></class>",
        )
    )
    result = run_gate(report, source_root)
    assert result.returncode == 1
    assert "glossleaf/__init__.py: line 100.00%, branch 98.00%" in result.stdout
    assert "global:" not in result.stdout


def test_module_gate_rejects_low_branch_coverage(tmp_path: Path) -> None:
    source_root = make_source_root(tmp_path, "glossleaf/__init__.py")
    report = tmp_path / "coverage.xml"
    report.write_text(
        xml_for(
            '<class filename="glossleaf/__init__.py"><lines>'
            '<line number="1" hits="1" branch="true" condition-coverage="50% (1/2)" />'
            "</lines></class>"
        )
    )
    result = run_gate(report, source_root)
    assert result.returncode == 1
    assert "branch 50.00%" in result.stdout


def test_module_gate_allows_modules_without_branch_points(tmp_path: Path) -> None:
    source_root = make_source_root(tmp_path, "glossleaf/__init__.py")
    report = tmp_path / "coverage.xml"
    report.write_text(
        xml_for(
            '<class filename="src/glossleaf/__init__.py"><lines>'
            '<line number="1" hits="1" />'
            "</lines></class>"
        )
    )
    assert run_gate(report, source_root).returncode == 0


def test_module_gate_rejects_a_missing_expected_module(tmp_path: Path) -> None:
    source_root = make_source_root(
        tmp_path, "glossleaf/__init__.py", "glossleaf/other.py"
    )
    report = tmp_path / "coverage.xml"
    report.write_text(
        xml_for(
            '<class filename="glossleaf/__init__.py"><lines>'
            '<line number="1" hits="1" />'
            "</lines></class>"
        )
    )
    result = run_gate(report, source_root)
    assert result.returncode == 1
    assert "Missing module coverage: glossleaf/other.py" in result.stdout


def test_module_gate_rejects_malformed_branch_data(tmp_path: Path) -> None:
    source_root = make_source_root(tmp_path, "glossleaf/__init__.py")
    report = tmp_path / "coverage.xml"
    report.write_text(
        xml_for(
            '<class filename="glossleaf/__init__.py"><lines>'
            '<line number="1" hits="1" branch="true" condition-coverage="unknown" />'
            "</lines></class>"
        )
    )
    result = run_gate(report, source_root)
    assert result.returncode == 1
    assert "Invalid condition-coverage" in result.stderr
