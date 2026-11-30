"""Desktop launcher for the local Glossleaf browser interface."""

from __future__ import annotations

import sys
from argparse import ArgumentParser
from collections.abc import Sequence

from glossleaf import web


def _run_web(argv: Sequence[str], *, launch_browser: bool) -> int:
    return web.main(argv, launch_browser=launch_browser)


def main(argv: Sequence[str] | None = None) -> int:
    """Start the local interface and open its loopback URL in a browser."""
    parser = ArgumentParser(add_help=False)
    parser.add_argument("--no-browser", action="store_true")
    args, remaining = parser.parse_known_args(argv)
    return _run_web(remaining, launch_browser=not args.no_browser)


if __name__ == "__main__":
    sys.exit(main())
