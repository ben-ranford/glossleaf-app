import json
from email.message import Message
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request

import pytest

from glossleaf.book_budget import BookBudget, Limits, Price, Reply
from glossleaf.provider_messages import (
    AnthropicConfig,
    OllamaConfig,
    _anthropic_body,
    _anthropic_reply,
    _Client,
    _default_opener,
    _ollama_base_url,
    _ollama_body,
    _ollama_reply,
    _RejectRedirects,
    messages_dispatch,
)
from glossleaf.responses import MAX_RESPONSE_BYTES, ProviderError

PAYLOAD: dict[str, object] = {
    "excerpt": "An eddy spun.",
    "language": "es",
    "level": "B1",
    "hint_type": "translate",
    "terms": [{"id": "w1", "phrase": "eddy"}],
}


def budget() -> BookBudget:
    return BookBudget(Limits(2, 100_000, 10, 80), Price(0, 0))


def test_builds_official_structured_output_documents() -> None:
    anthropic = json.loads(_anthropic_body("claude", 80, PAYLOAD))
    assert anthropic["model"] == "claude" and anthropic["max_tokens"] == 80
    assert anthropic["output_config"]["format"]["type"] == "json_schema"
    assert anthropic["messages"][0]["role"] == "user"
    assert "eddy" in anthropic["messages"][0]["content"]
    ollama = json.loads(_ollama_body("local", 80, PAYLOAD))
    assert ollama["model"] == "local" and ollama["stream"] is False
    assert ollama["think"] is False and ollama["options"]["num_predict"] == 80
    assert ollama["format"]["required"] == ["records"]
    assert [item["role"] for item in ollama["messages"]] == ["system", "user"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("http://127.0.0.1:11434", "http://127.0.0.1:11434"),
        ("http://host.docker.internal:11434/", "http://host.docker.internal:11434"),
        ("https://10.0.0.2:11434", "https://10.0.0.2:11434"),
    ],
)
def test_ollama_base_url_accepts_permitted_endpoints(value: str, expected: str) -> None:
    assert _ollama_base_url(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "http://example.test:11434",
        "http://169.254.169.254:11434",
        "http://127.0.0.1",
        "http://127.0.0.1:0",
        "http://127.0.0.1:11434/api",
        "http://127.0.0.1:bad",
        "http://user@127.0.0.1:11434",
        "ftp://127.0.0.1:11434",
    ],
)
def test_ollama_base_url_rejects_unpermitted_endpoints(value: str) -> None:
    with pytest.raises(ValueError, match="permitted Ollama"):
        _ollama_base_url(value)


def test_configs_read_required_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "key")
    monkeypatch.setenv("GLOSSLEAF_ANTHROPIC_MODEL", "claude")
    monkeypatch.setenv("GLOSSLEAF_OLLAMA_MODEL", "llama")
    monkeypatch.setenv("GLOSSLEAF_OLLAMA_BASE_URL", "http://host.docker.internal:11434")
    assert AnthropicConfig.from_environment() == AnthropicConfig("claude", "key")
    assert (
        OllamaConfig.from_environment().chat_url
        == "http://host.docker.internal:11434/api/chat"
    )
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
        AnthropicConfig.from_environment()


def test_parses_anthropic_and_ollama_replies() -> None:
    assert _anthropic_reply(
        b'{"id":"id","stop_reason":"end_turn","content":[{"type":"text","text":"{\\"records\\":[]}"}],"usage":{"input_tokens":3,"output_tokens":2}}',
        None,
    ) == Reply('{"records":[]}', 3, 2)
    assert _ollama_reply(
        b'{"done":true,"message":{"content":"{\\"records\\":[]}"},"prompt_eval_count":3,"eval_count":2}',
        None,
    ) == Reply('{"records":[]}', 3, 2)
    assert _ollama_reply(b'{"done":true,"message":{"content":"ok"}}', None) == Reply(
        "ok", None, None
    )
    assert _default_opener() is not None


@pytest.mark.parametrize(
    ("parser", "raw"),
    [
        (_anthropic_reply, b"{"),
        (_anthropic_reply, b'{"content":[]}'),
        (_anthropic_reply, b'{"usage":{"input_tokens":1,"output_tokens":1}}'),
        (_ollama_reply, b"[]"),
        (_ollama_reply, b"{}"),
        (_ollama_reply, b'{"done":true,"message":{"content":"ok"},"eval_count":1}'),
    ],
)
def test_rejects_invalid_provider_replies(parser: Any, raw: bytes) -> None:
    with pytest.raises(ProviderError):
        parser(raw, None)


class Response:
    def __init__(self, body: bytes) -> None:
        self.body = body
        self.headers = Message()
        self.headers["x-request-id"] = "request-id"

    def __enter__(self) -> "Response":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self, _: int) -> bytes:
        return self.body


def test_client_uses_post_without_redirects_or_proxies() -> None:
    seen: dict[str, Any] = {}

    def open_request(request: Request, timeout: float) -> Response:
        seen.update(url=request.full_url, headers=request.headers, timeout=timeout)
        return Response(b'{"done":true,"message":{"content":"ok"}}')

    client = _Client(
        "http://127.0.0.1:11434/api/chat",
        {"x-key": "value"},
        _ollama_reply,
        opener=open_request,
    )
    assert client.send(b"{}", 1) == Reply("ok", None, None)
    assert seen["url"].endswith("/api/chat") and seen["headers"]["X-key"] == "value"
    with pytest.raises(ProviderError, match="request exceeds"):
        client.send(b"x" * (MAX_RESPONSE_BYTES + 1), 1)
    with pytest.raises(ProviderError, match="timed out"):
        client.send(b"{}", 0)
    assert (
        _RejectRedirects().redirect_request(
            Request("http://127.0.0.1"), None, 302, "", Message(), ""
        )
        is None
    )


def test_client_sanitises_transport_errors() -> None:
    def failed(_: Request, timeout: float) -> Response:
        raise HTTPError("http://127.0.0.1", 500, "secret excerpt", Message(), None)

    client = _Client(
        "http://127.0.0.1:11434/api/chat", {}, _ollama_reply, opener=failed
    )
    with pytest.raises(ProviderError, match="request failed") as received:
        client.send(b"{}", 1)
    assert "secret" not in str(received.value)


def test_client_rejects_oversized_responses() -> None:
    client = _Client(
        "http://127.0.0.1:11434/api/chat",
        {},
        _ollama_reply,
        opener=lambda _request, *, timeout: Response(b"x" * (MAX_RESPONSE_BYTES + 1)),
    )
    with pytest.raises(ProviderError, match="response exceeds"):
        client.send(b"{}", 1)


def test_messages_dispatch_budgets_and_labels(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "key")
    monkeypatch.setenv("GLOSSLEAF_ANTHROPIC_MODEL", "claude")
    monkeypatch.setenv("GLOSSLEAF_OLLAMA_MODEL", "llama")
    sent: list[bytes] = []

    class Client:
        def __init__(self, *_: object, **__: object) -> None:
            pass

        def send(self, body: bytes, timeout: float) -> Reply:
            sent.append(body)
            assert timeout > 0
            return Reply('{"records":[]}', 1, 1)

    monkeypatch.setattr("glossleaf.provider_messages._Client", Client)
    dispatch, label = messages_dispatch("anthropic", budget())
    assert label == "claude" and dispatch(PAYLOAD) == '{"records":[]}'
    assert json.loads(sent[0])["output_config"]["format"]["type"] == "json_schema"
    dispatch, label = messages_dispatch("ollama", budget())
    assert label.endswith("#llama") and dispatch(PAYLOAD) == '{"records":[]}'
    with pytest.raises(ValueError, match="Unsupported"):
        messages_dispatch("other", budget())  # type: ignore[arg-type]
