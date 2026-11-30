import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]


def run_gate(xml: Path, minimum: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "scripts/check_package_coverage.py",
            str(xml),
            "--minimum",
            minimum,
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )


def test_package_gate_accepts_full_line_and_branch_coverage(tmp_path: Path) -> None:
    report = tmp_path / "coverage.xml"
    report.write_text(
        '<coverage><packages><package name="src.glossleaf">'
        '<classes><class><lines><line number="1" hits="1" branch="true" '
        'condition-coverage="100% (2/2)" /></lines></class></classes>'
        "</package></packages></coverage>"
    )
    assert run_gate(report, "98").returncode == 0


def test_package_gate_rejects_low_branch_coverage(tmp_path: Path) -> None:
    report = tmp_path / "coverage.xml"
    report.write_text(
        '<coverage><packages><package name="src.glossleaf">'
        '<classes><class><lines><line number="1" hits="1" branch="true" '
        'condition-coverage="50% (1/2)" /></lines></class></classes>'
        "</package></packages></coverage>"
    )
    result = run_gate(report, "98")
    assert result.returncode == 1
    assert "branch 50.00%" in result.stdout


def test_package_gate_rejects_a_missing_expected_package(tmp_path: Path) -> None:
    report = tmp_path / "coverage.xml"
    report.write_text("<coverage><packages /></coverage>")
    result = run_gate(report, "98")
    assert result.returncode == 1
    assert "Missing package coverage: src.glossleaf" in result.stdout
    assert "no executable source lines" in result.stdout


def test_package_gate_uses_exact_counts_not_displayed_rates(tmp_path: Path) -> None:
    report = tmp_path / "coverage.xml"
    report.write_text(
        '<coverage><packages><package name="src.glossleaf">'
        '<classes><class><lines><line number="1" hits="1" branch="true" '
        'condition-coverage="97% (97/99)" /></lines></class></classes>'
        "</package></packages></coverage>"
    )
    result = run_gate(report, "98")
    assert result.returncode == 1
    assert "branch 97.98%" in result.stdout


def test_package_gate_rejects_low_global_line_coverage(tmp_path: Path) -> None:
    report = tmp_path / "coverage.xml"
    report.write_text(
        '<coverage><packages><package name="src.glossleaf"><classes><class><lines>'
        '<line number="1" hits="1" /><line number="2" hits="0" />'
        "</lines></class></classes></package></packages></coverage>"
    )
    result = run_gate(report, "98")
    assert result.returncode == 1
    assert "global: line 50.00%" in result.stdout
