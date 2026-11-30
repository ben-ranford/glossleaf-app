import runpy
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from glossleaf import desktop, web


def test_desktop_starts_browser_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def start(args: Sequence[str], *, launch_browser: bool) -> int:
        seen["args"] = args
        seen["launch_browser"] = launch_browser
        return 0

    monkeypatch.setattr(desktop, "_run_web", start)
    assert desktop.main(["--port", "0"]) == 0
    assert seen == {"args": ["--port", "0"], "launch_browser": True}


def test_desktop_can_skip_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def start(args: Sequence[str], *, launch_browser: bool) -> int:
        seen["args"] = args
        seen["launch_browser"] = launch_browser
        return 0

    monkeypatch.setattr(desktop, "_run_web", start)
    assert desktop.main(["--no-browser", "--port", "0"]) == 0
    assert seen == {"args": ["--port", "0"], "launch_browser": False}


def test_run_web_delegates_to_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web, "main", lambda args, **kwargs: 7)
    assert desktop._run_web(["--port", "0"], launch_browser=True) == 7


def test_module_entry_point_propagates_the_server_exit_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "argv", ["glossleaf.desktop", "--no-browser"])

    def serve(args: Sequence[str], *, launch_browser: bool) -> int:
        assert not args and not launch_browser
        return 7

    monkeypatch.setattr(web, "main", serve)
    with pytest.raises(SystemExit) as exit_status:
        runpy.run_path(str(Path(desktop.__file__)), run_name="__main__")
    assert exit_status.value.code == 7
