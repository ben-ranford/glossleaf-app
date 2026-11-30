from __future__ import annotations

import base64
import socket
import threading
from http.server import ThreadingHTTPServer
from typing import Any

import pytest
from test_chaptarr import post
from test_chaptarr import receiver as receiver

from glossleaf.chaptarr import ChaptarrRequest, ChaptarrServer


def test_connection_cap_releases_idle_handler_slot(
    receiver: ChaptarrServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = threading.Event()
    released = threading.Event()
    original = ChaptarrServer.process_request_thread

    def track(
        server: ChaptarrServer, request: socket.socket, address: tuple[str, int]
    ) -> None:
        started.set()
        try:
            original(server, request, address)
        finally:
            released.set()

    monkeypatch.setattr(receiver, "_connections", threading.BoundedSemaphore(1))
    monkeypatch.setattr(ChaptarrServer, "process_request_thread", track)
    endpoint = ("127.0.0.1", receiver.server_port)
    with socket.create_connection(endpoint, timeout=2) as idle:
        idle.sendall(b"POST /chaptarr HTTP/1.0\r\n")
        assert started.wait(2)
        with socket.create_connection(endpoint, timeout=2) as excess:
            assert excess.recv(1) == b""
        assert not released.is_set()
    assert released.wait(2)
    released.clear()
    assert post(receiver, {"eventType": "Test"})[:2] == (200, {"status": "ok"})
    assert released.wait(2)


def test_connection_slot_released_if_thread_start_fails(
    receiver: ChaptarrServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args: object) -> None:
        raise RuntimeError("no thread available")

    monkeypatch.setattr(receiver, "_connections", threading.BoundedSemaphore(1))
    monkeypatch.setattr(ThreadingHTTPServer, "process_request", fail)
    with socket.socket() as request, pytest.raises(RuntimeError, match="no thread"):
        receiver.process_request(request, ("127.0.0.1", 0))
    assert receiver._connections.acquire(blocking=False)
    receiver._connections.release()


@pytest.mark.parametrize("partial_body", [False, True])
def test_header_and_body_reads_have_a_deadline(
    receiver: ChaptarrServer, monkeypatch: pytest.MonkeyPatch, partial_body: bool
) -> None:
    def unexpected(*args: object) -> None:
        pytest.fail("An incomplete webhook reached conversion")

    monkeypatch.setattr(ChaptarrRequest, "_event", unexpected)
    monkeypatch.setattr(ChaptarrRequest, "read_timeout", 0.15)
    monkeypatch.setattr(ChaptarrRequest, "timeout", 10)
    prefix = b"POST /chaptarr HTTP/1.0\r\n"
    if partial_body:
        token = base64.b64encode(b"glossleaf:secret")
        prefix += (
            b"Authorization: Basic " + token + b"\r\n"
            b"Content-Type: application/json\r\n"
            b"Content-Length: 20\r\n\r\n{"
        )
    with socket.create_connection(
        ("127.0.0.1", receiver.server_port), timeout=2
    ) as peer:
        peer.sendall(prefix)
        assert peer.recv(1) == b""


def test_body_completion_cancels_deadline_before_conversion(
    receiver: ChaptarrServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    expired = threading.Event()

    def convert(
        request: ChaptarrRequest, payload: dict[str, Any]
    ) -> tuple[dict[str, object], int]:
        assert payload == {"eventType": "Test"}
        assert not expired.wait(0.4)
        return {"status": "ok"}, 200

    monkeypatch.setattr(ChaptarrRequest, "read_timeout", 0.2)
    monkeypatch.setattr(ChaptarrRequest, "_interrupt_read", lambda _: expired.set())
    monkeypatch.setattr(ChaptarrRequest, "_event", convert)
    assert post(receiver, {"eventType": "Test"})[:2] == (200, {"status": "ok"})


def test_disconnected_client_is_silent(
    receiver: ChaptarrServer,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def disconnected(*args: object) -> None:
        raise ConnectionResetError

    monkeypatch.setattr(ChaptarrRequest, "_event", disconnected)
    with pytest.raises(ConnectionError):
        post(receiver, {"eventType": "Test"})
    assert capsys.readouterr().err == ""
