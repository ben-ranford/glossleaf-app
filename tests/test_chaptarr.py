from __future__ import annotations

import base64
import http.client
import json
import socket
import threading
from collections.abc import Generator
from pathlib import Path, PurePosixPath

import pytest

from glossleaf.chaptarr import (
    ChaptarrServer,
    RequestError,
    Settings,
    _prefix,
    _safe_relative,
    settings_from_environment,
)
from glossleaf.selection import Profile


@pytest.fixture
def receiver(tmp_path: Path) -> Generator[ChaptarrServer, None, None]:
    source, output = tmp_path / "in", tmp_path / "out"
    source.mkdir()
    output.mkdir()
    server = ChaptarrServer(
        "127.0.0.1",
        0,
        Settings(source, output, PurePosixPath("/ebooks"), "secret", Profile()),
    )
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    yield server
    server.shutdown()
    thread.join()
    server.server_close()


def post(
    server: ChaptarrServer, payload: object, password: str = "secret"
) -> tuple[int, object, dict[str, str]]:
    connection = http.client.HTTPConnection("127.0.0.1", server.server_port)
    token = base64.b64encode(f"glossleaf:{password}".encode()).decode()
    body = json.dumps(payload).encode()
    connection.request(
        "POST",
        "/chaptarr",
        body,
        {"Authorization": f"Basic {token}", "Content-Type": "application/json"},
    )
    response = connection.getresponse()
    result = response.status, json.loads(response.read()), dict(response.getheaders())
    connection.close()
    return result


def test_health_test_auth_and_non_epub(receiver: ChaptarrServer) -> None:
    assert post(receiver, {"eventType": "TeSt", "bookFiles": "ignored"})[:2] == (
        200,
        {"status": "ok"},
    )
    status, body, headers = post(receiver, {"eventType": "Test"}, "bad")
    assert (status, body, headers["WWW-Authenticate"]) == (
        401,
        {"error": "Unauthorized."},
        'Basic realm="Glossleaf"',
    )
    assert post(
        receiver, {"eventType": "Download", "bookFiles": [{"path": "/ebooks/a.pdf"}]}
    )[:2] == (200, {"completed": 0, "skipped": 0, "ignored": 1, "failed": 0})


@pytest.mark.parametrize(
    "path",
    [
        "/outside/a.epub",
        "/ebooks/../a.epub",
        "/ebooks/a:b.epub",
        "/ebooks/a\\b.epub",
        "/ebooks/a\x01.epub",
    ],
)
def test_path_confinement(path: str) -> None:
    with pytest.raises(RequestError):
        _safe_relative(path, PurePosixPath("/ebooks"))
    assert _safe_relative("/ebooks/a/BOOK.EPUB", PurePosixPath("/ebooks")) == Path(
        "a/BOOK.EPUB"
    )


def test_required_disjoint_environment(tmp_path: Path) -> None:
    source, output = tmp_path / "in", tmp_path / "out"
    source.mkdir()
    output.mkdir()
    environment = {
        "GLOSSLEAF_CHAPTARR_PASSWORD": "secret",
        "GLOSSLEAF_CHAPTARR_INPUT_ROOT": str(source),
        "GLOSSLEAF_CHAPTARR_OUTPUT_ROOT": str(output),
    }
    assert settings_from_environment(environment).output_root == output.resolve()
    environment["GLOSSLEAF_CHAPTARR_OUTPUT_ROOT"] = str(source)
    with pytest.raises(ValueError, match="disjoint"):
        settings_from_environment(environment)


@pytest.mark.parametrize("prefix", ["ebooks", "/", "/ebooks/../other", "/ebooks/a:b"])
def test_prefix_rejects_unsafe_values(prefix: str) -> None:
    with pytest.raises(ValueError):
        _prefix(prefix)


def test_environment_rejects_symlink_and_advanced_profile(tmp_path: Path) -> None:
    source, output = tmp_path / "in", tmp_path / "out"
    source.mkdir()
    output.mkdir()
    link = tmp_path / "link"
    link.symlink_to(source, target_is_directory=True)
    environment = {
        "GLOSSLEAF_CHAPTARR_PASSWORD": "secret",
        "GLOSSLEAF_CHAPTARR_INPUT_ROOT": str(link),
        "GLOSSLEAF_CHAPTARR_OUTPUT_ROOT": str(output),
    }
    with pytest.raises(ValueError, match="real directory"):
        settings_from_environment(environment)
    profile = tmp_path / "profile.toml"
    profile.write_text(
        "schema_version = 3\nreading_level = 'A1'\n[advanced]\nenabled = true\n"
    )
    environment["GLOSSLEAF_CHAPTARR_INPUT_ROOT"] = str(source)
    environment["GLOSSLEAF_CHAPTARR_PROFILE"] = str(profile)
    with pytest.raises(ValueError, match="offline"):
        settings_from_environment(environment)


def test_malformed_download_and_unknown_events(receiver: ChaptarrServer) -> None:
    assert post(receiver, {"eventType": "Rename"})[:2] == (
        200,
        {"completed": 0, "skipped": 0, "ignored": 0, "failed": 0},
    )
    assert post(receiver, {"eventType": "Download", "isUpgrade": True})[:2] == (
        200,
        {"completed": 0, "skipped": 0, "ignored": 0, "failed": 0},
    )
    assert post(receiver, {"eventType": "Download"})[:2] == (
        400,
        {"error": "Invalid Chaptarr webhook."},
    )


def test_body_content_type_and_path_errors(receiver: ChaptarrServer) -> None:
    connection = http.client.HTTPConnection("127.0.0.1", receiver.server_port)
    token = base64.b64encode(b"glossleaf:secret").decode()
    connection.request(
        "POST",
        "/chaptarr",
        b"{}",
        {"Authorization": f"Basic {token}", "Content-Type": "text/plain"},
    )
    response = connection.getresponse()
    assert (response.status, json.loads(response.read())) == (
        415,
        {"error": "Invalid Chaptarr webhook."},
    )
    connection.close()
    connection = http.client.HTTPConnection("127.0.0.1", receiver.server_port)
    connection.request(
        "POST",
        "/other",
        b"{}",
        {"Authorization": f"Basic {token}", "Content-Type": "application/json"},
    )
    response = connection.getresponse()
    assert response.status == 404
    response.read()
    connection.close()


def test_auth_and_event_limits(receiver: ChaptarrServer) -> None:
    connection = http.client.HTTPConnection("127.0.0.1", receiver.server_port)
    connection.request("POST", "/chaptarr", b"{}", {"Content-Type": "application/json"})
    response = connection.getresponse()
    assert response.status == 401
    response.read()
    connection.close()
    connection = http.client.HTTPConnection("127.0.0.1", receiver.server_port)
    connection.request(
        "POST",
        "/chaptarr",
        b"{}",
        {"Authorization": "Basic !", "Content-Type": "application/json"},
    )
    response = connection.getresponse()
    assert response.status == 401
    response.read()
    connection.close()
    assert post(receiver, {})[:2] == (400, {"error": "Invalid Chaptarr webhook."})
    assert post(receiver, {"eventType": "Download", "bookFiles": [{}]})[:2] == (
        400,
        {"error": "Invalid Chaptarr webhook."},
    )
    assert post(receiver, {"eventType": "Download", "bookFiles": [{}] * 33})[:2] == (
        400,
        {"error": "Invalid Chaptarr webhook."},
    )


def _raw_request(server: ChaptarrServer, request: bytes) -> tuple[int, bytes]:
    with socket.create_connection(("127.0.0.1", server.server_port)) as connection:
        connection.sendall(request)
        connection.shutdown(socket.SHUT_WR)
        response = b""
        while chunk := connection.recv(4096):
            response += chunk
    return int(response.split(b" ", 2)[1]), response


def _raw_headers(extra: str = "") -> bytes:
    token = base64.b64encode(b"glossleaf:secret").decode()
    return (
        "POST /chaptarr HTTP/1.1\r\n"
        "Host: localhost\r\n"
        f"Authorization: Basic {token}\r\n"
        "Content-Type: application/json\r\n"
        f"{extra}\r\n\r\n"
    ).encode()


def test_protocol_length_transfer_and_json_errors(receiver: ChaptarrServer) -> None:
    assert (
        _raw_request(receiver, _raw_headers("Content-Length: nope") + b"{}")[0] == 400
    )
    assert (
        _raw_request(
            receiver,
            _raw_headers("Transfer-Encoding: chunked\r\nContent-Length: 2") + b"{}",
        )[0]
        == 400
    )
    assert (
        _raw_request(receiver, _raw_headers("Content-Length: 65537") + b"x" * 65537)[0]
        == 413
    )
    assert _raw_request(receiver, _raw_headers("Content-Length: 5") + b"{}")[0] == 400
    assert _raw_request(receiver, _raw_headers("Content-Length: 2") + b"[]")[0] == 400


def test_health_and_event_shape_edges(receiver: ChaptarrServer) -> None:
    connection = http.client.HTTPConnection("127.0.0.1", receiver.server_port)
    connection.request("GET", "/health")
    response = connection.getresponse()
    assert (response.status, json.loads(response.read())) == (200, {"status": "ok"})
    connection.request("GET", "/missing")
    response = connection.getresponse()
    assert response.status == 404
    response.read()
    connection.close()
    assert post(receiver, {"eventType": 3})[:2] == (
        400,
        {"error": "Invalid Chaptarr webhook."},
    )
    assert post(receiver, {"eventType": "Download", "bookFiles": "bad"})[:2] == (
        400,
        {"error": "Invalid Chaptarr webhook."},
    )
    assert post(
        receiver, {"eventType": "Download", "bookFiles": [{"path": "/ebooks"}]}
    )[:2] == (400, {"error": "Invalid Chaptarr webhook."})
    assert post(
        receiver,
        {
            "eventType": "Download",
            "bookFiles": [{"path": f"/ebooks/{number}.epub"} for number in range(5)],
        },
    )[:2] == (400, {"error": "Invalid Chaptarr webhook."})


def test_missing_and_non_directory_roots(tmp_path: Path) -> None:
    output = tmp_path / "out"
    output.mkdir()
    environment = {
        "GLOSSLEAF_CHAPTARR_PASSWORD": "secret",
        "GLOSSLEAF_CHAPTARR_OUTPUT_ROOT": str(output),
    }
    with pytest.raises(ValueError, match="INPUT_ROOT is required"):
        settings_from_environment(environment)
    source = tmp_path / "source-file"
    source.write_text("not a directory")
    environment["GLOSSLEAF_CHAPTARR_INPUT_ROOT"] = str(source)
    with pytest.raises(ValueError, match="real directory"):
        settings_from_environment(environment)
