"""Enforce strict line and branch coverage for every first-party module."""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as element_tree
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path


@dataclass(frozen=True)
class CoverageCounts:
    line_covered: int = 0
    line_valid: int = 0
    branch_covered: int = 0
    branch_valid: int = 0

    def __add__(self, other: CoverageCounts) -> CoverageCounts:
        return CoverageCounts(
            self.line_covered + other.line_covered,
            self.line_valid + other.line_valid,
            self.branch_covered + other.branch_covered,
            self.branch_valid + other.branch_valid,
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("coverage_xml", type=Path)
    parser.add_argument("--minimum", type=Decimal, required=True)
    parser.add_argument("--source-root", type=Path, default=Path("src"))
    return parser.parse_args()


def expected_modules(source_root: Path) -> set[str]:
    """Return coverage.py XML filenames for all first-party Python modules."""
    return {
        path.relative_to(source_root).as_posix()
        for path in source_root.rglob("*.py")
        if "__pycache__" not in path.parts
    }


def meets_minimum(covered: int, valid: int, minimum: Decimal) -> bool:
    """Use counts, not displayed percentages, and require coverage *above* minimum."""
    return valid == 0 or Decimal(covered) * 100 > Decimal(valid) * minimum


def display_rate(covered: int, valid: int) -> str:
    return "n/a" if valid == 0 else f"{covered * 100 / valid:.2f}%"


def coverage_counts(class_element: element_tree.Element) -> CoverageCounts:
    line_covered = 0
    line_valid = 0
    branch_covered = 0
    branch_valid = 0
    for line in class_element.findall("./lines/line"):
        line_valid += 1
        line_covered += int(line.attrib.get("hits", "0")) > 0
        if line.attrib.get("branch") == "true":
            condition_coverage = line.attrib.get("condition-coverage", "")
            try:
                fraction = condition_coverage.rsplit("(", maxsplit=1)[1].rstrip(")")
                covered, valid = (
                    int(value) for value in fraction.split("/", maxsplit=1)
                )
            except (IndexError, ValueError):
                raise ValueError(
                    "Invalid condition-coverage for "
                    f"line {line.attrib.get('number', '<unknown>')}: "
                    f"{condition_coverage!r}"
                ) from None
            branch_covered += covered
            branch_valid += valid
    return CoverageCounts(line_covered, line_valid, branch_covered, branch_valid)


def report_modules(root: element_tree.Element) -> dict[str, CoverageCounts]:
    """Read coverage.py XML classes by their source-relative filenames."""
    modules: dict[str, CoverageCounts] = {}
    for class_element in root.findall("./packages/package/classes/class"):
        filename = class_element.attrib.get("filename")
        if not filename:
            continue
        normalized = filename.replace("\\", "/")
        normalized = normalized.split("/src/", maxsplit=1)[-1].removeprefix("src/")
        counts = coverage_counts(class_element)
        modules[normalized] = modules.get(normalized, CoverageCounts()) + counts
    return modules


def failure_message(name: str, counts: CoverageCounts, minimum: Decimal) -> str:
    return (
        f"{name}: line {display_rate(counts.line_covered, counts.line_valid)}, "
        f"branch {display_rate(counts.branch_covered, counts.branch_valid)} "
        f"(must be > {minimum}%)"
    )


def main() -> int:
    args = parse_args()
    if args.minimum < 0 or args.minimum >= 100:
        print("--minimum must be at least 0 and less than 100", file=sys.stderr)
        return 2
    try:
        root = element_tree.parse(args.coverage_xml).getroot()
        modules = report_modules(root)
    except (OSError, element_tree.ParseError, ValueError) as error:
        print(
            f"Cannot read coverage report {args.coverage_xml}: {error}", file=sys.stderr
        )
        return 1

    expected = expected_modules(args.source_root)
    failures: list[str] = []
    missing = sorted(expected - modules.keys())
    if missing:
        failures.append("Missing module coverage: " + ", ".join(missing))

    totals = CoverageCounts()
    for name in sorted(expected & modules.keys()):
        counts = modules[name]
        totals += counts
        if not (
            meets_minimum(counts.line_covered, counts.line_valid, args.minimum)
            and meets_minimum(counts.branch_covered, counts.branch_valid, args.minimum)
        ):
            failures.append(failure_message(name, counts, args.minimum))

    if not totals.line_valid:
        failures.append("Global coverage report contains no executable source lines")
    elif not (
        meets_minimum(totals.line_covered, totals.line_valid, args.minimum)
        and meets_minimum(totals.branch_covered, totals.branch_valid, args.minimum)
    ):
        failures.append(failure_message("global", totals, args.minimum))

    if failures:
        print("Module coverage failed:\n" + "\n".join(failures))
        return 1
    print(
        "Every module and the global total are above "
        f"{args.minimum:.2f}% line and branch coverage."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
