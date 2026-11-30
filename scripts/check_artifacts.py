"""Check repository artifacts which do not require later implementation work."""

from __future__ import annotations

from pathlib import Path


def main() -> int:
    required = (
        Path("THIRD_PARTY_NOTICES.md"),
        Path("hooks/pre-commit"),
        Path("hooks/pre-merge-commit"),
        Path("scripts/install-hooks.sh"),
    )
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        print("Missing required artifacts: " + ", ".join(missing))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
