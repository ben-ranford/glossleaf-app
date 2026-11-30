import socket
from pathlib import Path

import pytest

import glossleaf.chaptarr as chaptarr


@pytest.fixture
def configured_receiver(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    input_root = tmp_path / "input"
    output_root = tmp_path / "output"
    input_root.mkdir()
    output_root.mkdir()
    monkeypatch.setenv("GLOSSLEAF_CHAPTARR_PASSWORD", "test-password")
    monkeypatch.setenv("GLOSSLEAF_CHAPTARR_INPUT_ROOT", str(input_root))
    monkeypatch.setenv("GLOSSLEAF_CHAPTARR_OUTPUT_ROOT", str(output_root))
    monkeypatch.delenv("GLOSSLEAF_CHAPTARR_PATH_PREFIX", raising=False)
    monkeypatch.delenv("GLOSSLEAF_CHAPTARR_PROFILE", raising=False)


@pytest.mark.parametrize(
    ("arguments", "bind", "interrupt"),
    [
        ([], "127.0.0.1", False),
        (["--bind", "0.0.0.0", "--container"], "0.0.0.0", True),
    ],
)
def test_startup_binds_and_closes_listener(
    configured_receiver: None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
    bind: str,
    interrupt: bool,
) -> None:
    started: list[chaptarr.ChaptarrServer] = []

    def serve(server: chaptarr.ChaptarrServer) -> None:
        assert server.socket.getsockname() == (bind, server.server_port)
        assert server.server_port > 0
        started.append(server)
        if interrupt:
            raise KeyboardInterrupt

    monkeypatch.setattr(chaptarr.ChaptarrServer, "serve_forever", serve)

    assert chaptarr.main(["--port", "0", *arguments]) == 0
    (server,) = started
    assert server.socket.fileno() == -1
    assert capsys.readouterr().out == (
        f"Chaptarr webhook: http://127.0.0.1:{server.server_port}/chaptarr\n"
    )


@pytest.mark.parametrize("address", ["192.168.1.20", "127.0.0.2"])
def test_explicit_ipv4_is_passed_to_listener_and_advertised(
    configured_receiver: None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    address: str,
) -> None:
    real_server = chaptarr.ChaptarrServer
    listeners: list[tuple[str, int]] = []

    def bind_on_loopback(
        bind: str, port: int, settings: chaptarr.Settings
    ) -> chaptarr.ChaptarrServer:
        # The requested address need not exist on the test runner.
        server = real_server("127.0.0.1", port, settings)
        listeners.append((bind, server.server_port))
        return server

    monkeypatch.setattr(real_server, "serve_forever", lambda _: None)
    monkeypatch.setattr(chaptarr, "ChaptarrServer", bind_on_loopback)

    assert chaptarr.main(["--bind", address, "--port", "0"]) == 0
    ((bind, port),) = listeners
    assert bind == address
    assert capsys.readouterr().out == (
        f"Chaptarr webhook: http://{bind}:{port}/chaptarr\n"
    )


@pytest.mark.parametrize(
    ("arguments", "error"),
    [
        (["--bind", "not-an-address"], "must be an IPv4 address"),
        (["--bind", "0.0.0.0"], "requires --container"),
        (["--bind", "8.8.8.8"], "must be loopback or a private network address"),
        (["--port", "-1"], "must be from 0 through 65535"),
        (["--port", "65536"], "must be from 0 through 65535"),
    ],
)
def test_invalid_address_is_reported_before_startup(
    capsys: pytest.CaptureFixture[str], arguments: list[str], error: str
) -> None:
    with pytest.raises(SystemExit) as stopped:
        chaptarr.main(arguments)
    assert stopped.value.code == 2
    captured = capsys.readouterr()
    assert error in captured.err
    assert not captured.out


def test_missing_password_is_reported_before_startup(
    configured_receiver: None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("GLOSSLEAF_CHAPTARR_PASSWORD")

    with pytest.raises(SystemExit) as stopped:
        chaptarr.main(["--port", "0"])
    assert stopped.value.code == 2
    captured = capsys.readouterr()
    assert "GLOSSLEAF_CHAPTARR_PASSWORD" in captured.err
    assert not captured.out


def test_bind_failure_is_reported_before_startup(
    configured_receiver: None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def unavailable(bind: str, port: int, settings: chaptarr.Settings) -> None:
        raise OSError("test address unavailable")

    monkeypatch.setattr(chaptarr, "ChaptarrServer", unavailable)

    with pytest.raises(SystemExit) as stopped:
        chaptarr.main(["--port", "0"])
    assert stopped.value.code == 2
    captured = capsys.readouterr()
    assert "test address unavailable" in captured.err
    assert not captured.out


def test_listener_bind_never_uses_reverse_dns(
    configured_receiver: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*args: object, **kwargs: object) -> str:
        raise AssertionError("reverse DNS must not run during listener bind")

    monkeypatch.setattr(socket, "getfqdn", forbidden)
    server = chaptarr.ChaptarrServer(
        "127.0.0.1", 0, chaptarr.settings_from_environment()
    )
    try:
        assert server.server_port > 0
    finally:
        server.server_close()
