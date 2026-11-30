from __future__ import annotations

import json
from email.message import Message
from urllib.error import HTTPError, URLError
from urllib.request import Request

import pytest

from glossleaf.responses import (
    MAX_RESPONSE_BYTES,
    ProviderError,
    ResponsesClient,
    _RejectRedirects,
    parse_response,
    request_document,
)


def complete(*, text: str = '{"records":[]}', usage: object = None) -> bytes:
    body: dict[str, object] = {
        "id": "provider-response",
        "status": "completed",
        "error": None,
        "output": [
            {"type": "message", "content": [{"type": "output_text", "text": text}]}
        ],
    }
    if usage is not None:
        body["usage"] = usage
    return json.dumps(body).encode()


@pytest.mark.parametrize(
    "body",
    [
        b"[]",
        b"{",
        b'{"status":"failed"}',
        b'{"status":"completed","error":null,"output":[]}',
    ],
)
def test_parse_rejects_invalid_responses(body: bytes) -> None:
    with pytest.raises(ProviderError):
        parse_response(body)


@pytest.mark.parametrize(
    "body",
    [
        b'{"status":"completed","error":null,"output":false}',
        b'{"status":"completed","error":null,"output":[false]}',
        b'{"status":"completed","error":null,"output":[{"type":"message","content":false}]}',
        b'{"status":"completed","error":null,"output":[{"type":"message","content":[false]}]}',
        b'{"status":"completed","error":null,"output":[{"type":"message","content":[{"type":"output_text","text":false}]}]}',
        b'{"status":"completed","error":null,"output":[{"type":"message","content":[{"type":"output_text","text":"a"},{"type":"output_text","text":"b"}]}]}',
    ],
)
def test_parse_rejects_invalid_output_shapes(body: bytes) -> None:
    with pytest.raises(ProviderError):
        parse_response(body)


def test_parser_rejects_duplicate_fields_and_uses_header_id() -> None:
    with pytest.raises(ProviderError, match="invalid JSON"):
        parse_response(b'{"status":"completed","status":"completed"}')
    raw = json.loads(complete())
    raw.pop("id")
    assert (
        parse_response(json.dumps(raw).encode(), "header-id").request_id == "header-id"
    )


def test_redirect_handler_refuses_redirects() -> None:
    assert _RejectRedirects().redirect_request(None) is None


def test_shared_request_document_has_no_route_or_provider_fields() -> None:
    document = request_document(
        "deployment-or-model",
        19,
        {
            "excerpt": "An eddy spun.",
            "language": "es",
            "level": "B2",
            "hint_type": "translate",
            "terms": [{"id": "w1", "phrase": "eddy"}],
        },
    )
    assert document["model"] == "deployment-or-model"
    assert "provider" not in document and "authorization" not in document
    assert document["max_output_tokens"] == 19


@pytest.mark.parametrize("model, output", [("", 1), ("model", 0)])
def test_request_document_requires_model_and_output_limit(
    model: str, output: int
) -> None:
    with pytest.raises(ValueError):
        request_document(model, output, {})


@pytest.mark.parametrize(
    "usage",
    [
        {"input_tokens": 1, "output_tokens": 2},
        {"input_tokens": -1, "output_tokens": 2},
        {"input_tokens": True, "output_tokens": 2},
        {},
        [],
    ],
)
def test_parse_usage(usage: object) -> None:
    if (
        usage is not None
        and usage == {"input_tokens": 1, "output_tokens": 2}
        and type(usage["input_tokens"]) is int
    ):
        assert parse_response(complete(usage=usage)).input_tokens == 1
    else:
        with pytest.raises(ProviderError):
            parse_response(complete(usage=usage))


class Response:
    def __init__(self, body: bytes) -> None:
        self.body = body
        self.headers = Message()
        self.headers["x-request-id"] = "request-id"

    def __enter__(self) -> Response:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self, limit: int) -> bytes:
        return self.body


def test_client_uses_bounded_https_request() -> None:
    seen: dict[str, object] = {}

    def open_request(request: Request, timeout: float) -> Response:
        seen["url"] = request.full_url
        seen["headers"] = request.headers
        seen["body"] = request.data
        seen["timeout"] = timeout
        return Response(complete(usage={"input_tokens": 1, "output_tokens": 2}))

    client = ResponsesClient(
        "https://example.test/responses", "secret", timeout=3, opener=open_request
    )
    response = client.send(b'{"safe":true}')
    assert (
        response.text == '{"records":[]}' and response.request_id == "provider-response"
    )
    assert seen["url"] == "https://example.test/responses" and seen["timeout"] == 3
    assert seen["body"] == b'{"safe":true}'
    headers = seen["headers"]
    assert isinstance(headers, dict) and headers["Authorization"] == "Bearer secret"


def test_client_honours_book_timeout() -> None:
    def open_request(request: Request, timeout: float) -> Response:
        assert timeout == 2
        return Response(complete())

    assert (
        ResponsesClient(
            "https://example.test", "secret", timeout=9, opener=open_request
        )
        .send(b"{}", timeout=2)
        .text
        == '{"records":[]}'
    )


@pytest.mark.parametrize("endpoint", ["http://example.test", "ftp://example.test"])
def test_client_requires_https(endpoint: str) -> None:
    with pytest.raises(ValueError, match="HTTPS"):
        ResponsesClient(endpoint, "secret")


@pytest.mark.parametrize("token, timeout", [(" ", 1), ("secret", 0), ("secret", -1)])
def test_client_rejects_invalid_configuration(token: str, timeout: float) -> None:
    with pytest.raises(ValueError):
        ResponsesClient("https://example.test", token, timeout=timeout)


@pytest.mark.parametrize(
    "error",
    [
        URLError("offline"),
        TimeoutError(),
        OSError("offline"),
        HTTPError("https://x", 429, "too many", Message(), None),
    ],
)
def test_client_redacts_transport_errors(error: Exception) -> None:
    def fail(request: Request, timeout: float) -> Response:
        raise error

    with pytest.raises(ProviderError, match="request failed") as received:
        ResponsesClient("https://example.test", "secret", opener=fail).send(
            b"secret book text"
        )
    assert "secret book text" not in str(received.value)


def test_client_rejects_large_bodies() -> None:
    def empty(request: Request, timeout: float) -> Response:
        return Response(b"")

    def oversized(request: Request, timeout: float) -> Response:
        return Response(b"x" * (MAX_RESPONSE_BYTES + 1))

    client = ResponsesClient("https://example.test", "secret", opener=empty)
    with pytest.raises(ProviderError, match="request exceeds"):
        client.send(b"x" * (MAX_RESPONSE_BYTES + 1))
    with pytest.raises(ProviderError, match="response exceeds"):
        ResponsesClient(
            "https://example.test",
            "secret",
            opener=oversized,
        ).send(b"{}")
    with pytest.raises(ProviderError, match="timed out"):
        client.send(b"{}", timeout=0)
