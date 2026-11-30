from collections.abc import Sequence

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
