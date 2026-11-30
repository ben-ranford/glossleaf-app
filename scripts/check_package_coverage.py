"""Check line and branch coverage for each first-party package."""

from __future__ import annotations

import argparse
import xml.etree.ElementTree as element_tree
from decimal import Decimal
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("coverage_xml", type=Path)
    parser.add_argument("--minimum", type=Decimal, required=True)
    return parser.parse_args()


def expected_packages(source_root: Path) -> set[str]:
    return {
        ".".join((source_root.name, *package.parent.relative_to(source_root).parts))
        for package in source_root.rglob("__init__.py")
    }


def meets_minimum(covered: int, valid: int, minimum: Decimal) -> bool:
    return valid == 0 or Decimal(covered) * 100 >= Decimal(valid) * minimum


def display_rate(covered: int, valid: int) -> str:
    return "n/a" if valid == 0 else f"{covered * 100 / valid:.2f}%"


def coverage_counts(package: element_tree.Element) -> tuple[int, int, int, int]:
    line_covered = 0
    line_valid = 0
    branch_covered = 0
    branch_valid = 0
    for line in package.findall(".//line"):
        line_valid += 1
        line_covered += int(line.attrib.get("hits", "0")) > 0
        if line.attrib.get("branch") == "true":
            fraction = line.attrib["condition-coverage"].split(" ")[1].strip("()")
            covered, valid = (int(value) for value in fraction.split("/"))
            branch_covered += covered
            branch_valid += valid
    return line_covered, line_valid, branch_covered, branch_valid


def main() -> int:
    args = parse_args()
    root = element_tree.parse(args.coverage_xml).getroot()
    packages = {
        package.attrib["name"]: package
        for package in root.findall("./packages/package")
    }
    expected = expected_packages(Path("src"))
    failures: list[str] = []
    missing = sorted(expected - packages.keys())
    if missing:
        failures.append("Missing package coverage: " + ", ".join(missing))
    totals = [0, 0, 0, 0]
    for name in sorted(expected & packages.keys()):
        counts = coverage_counts(packages[name])
        totals = [total + count for total, count in zip(totals, counts, strict=True)]
        line_covered, line_valid, branch_covered, branch_valid = counts
        if not (
            meets_minimum(line_covered, line_valid, args.minimum)
            and meets_minimum(branch_covered, branch_valid, args.minimum)
        ):
            failures.append(
                f"{name}: line {display_rate(line_covered, line_valid)}, branch "
                f"{display_rate(branch_covered, branch_valid)} "
                f"(minimum {args.minimum}%)"
            )
    line_covered, line_valid, branch_covered, branch_valid = totals
    if not line_valid:
        failures.append("Global coverage report contains no executable source lines")
    elif not (
        meets_minimum(line_covered, line_valid, args.minimum)
        and meets_minimum(branch_covered, branch_valid, args.minimum)
    ):
        failures.append(
            f"global: line {display_rate(line_covered, line_valid)}, branch "
            f"{display_rate(branch_covered, branch_valid)} (minimum {args.minimum}%)"
        )
    if failures:
        print("Package coverage failed:\n" + "\n".join(failures))
        return 1
    print(f"Every package meets {args.minimum:.2f}% line and branch coverage.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
