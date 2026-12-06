import json
from email.message import Message
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request

import pytest

from glossleaf import lmstudio
from glossleaf.book_budget import BookBudget, BudgetExceeded, Limits, Price
from glossleaf.lmstudio import (
    LMStudio,
    LMStudioConfig,
    _local_base_url,
    _RejectRedirects,
    list_models,
    request_body,
)
from glossleaf.responses import MAX_RESPONSE_BYTES, ProviderError, ResponsesReply


def budget() -> BookBudget:
    return BookBudget(Limits(2, 100_000, 10, 80), Price(0, 0))


CONFIG = LMStudioConfig("http://127.0.0.1:1234/v1", "local-model", "secret")
PAYLOAD: dict[str, object] = {
    "excerpt": "An eddy spun.",
    "language": "es",
    "level": "B1",
    "hint_type": "translate",
    "terms": [{"id": "w1", "phrase": "eddy"}],
}


@pytest.mark.parametrize(
    "value",
    [
        "http://example.test/v1",
        "http://8.8.8.8:1234/v1",
        "http://169.254.169.254:1234/v1",
        "http://0.0.0.0:1234/v1",
        "http://[::]:1234/v1",
        "http://[fe80::1]:1234/v1",
        "ftp://127.0.0.1/v1",
        "http://user@127.0.0.1/v1",
        "http://127.0.0.1/other",
        "http://127.0.0.1/v1",
        "http://127.0.0.1:0/v1",
        "http://127.0.0.1:65536/v1",
        "http://127.0.0.1/v1?x=1",
        "http://127.0.0.1/v1#x",
        "http://127.0.0.1/v1/ ",
    ],
)
def test_rejects_an_unpermitted_lmstudio_base_url(value: str) -> None:
    with pytest.raises(ValueError, match="permitted LM Studio"):
        _local_base_url(value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("http://localhost:1234/v1", "http://localhost:1234/v1"),
        ("http://127.0.0.1:1234/v1", "http://127.0.0.1:1234/v1"),
        ("http://[::1]:1234/v1", "http://[::1]:1234/v1"),
        ("http://10.1.2.3:1234/v1", "http://10.1.2.3:1234/v1"),
        ("http://172.16.2.3:1234/v1", "http://172.16.2.3:1234/v1"),
        ("http://192.168.2.3:1234/v1", "http://192.168.2.3:1234/v1"),
        ("http://[fd12:3456::1]:1234/v1", "http://[fd12:3456::1]:1234/v1"),
        (
            "http://host.docker.internal:1234/v1",
            "http://host.docker.internal:1234/v1",
        ),
    ],
)
def test_accepts_loopback_private_and_docker_lmstudio_endpoints(
    value: str, expected: str
) -> None:
    assert _local_base_url(value) == expected


def test_config_uses_env_and_hides_the_optional_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GLOSSLEAF_LMSTUDIO_MODEL", "model")
    monkeypatch.setenv("LM_API_TOKEN", "private-token")
    config = LMStudioConfig.from_environment()
    assert config.base_url == "http://127.0.0.1:1234/v1"
    assert config.chat_completions_url.endswith("/v1/chat/completions")
    assert "private-token" not in repr(config)
    assert (
        LMStudioConfig.from_environment("interactive-model").model
        == "interactive-model"
    )
    monkeypatch.delenv("GLOSSLEAF_LMSTUDIO_MODEL")
    with pytest.raises(ValueError, match="GLOSSLEAF_LMSTUDIO_MODEL"):
        LMStudioConfig.from_environment()
    with pytest.raises(ValueError, match="printable"):
        LMStudioConfig(model=" local\nmodel")


def test_transport_rejects_redirects() -> None:
    assert (
        _RejectRedirects().redirect_request(
            Request("http://127.0.0.1:1234/v1/models"),
            None,
            302,
            "Found",
            Message(),
            "http://example.test/models",
        )
        is None
    )


def test_default_opener_disables_redirects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[object] = []

    class Opener:
        open = object()

    def build(*handlers: object) -> Opener:
        seen.extend(handlers)
        return Opener()

    monkeypatch.setattr(lmstudio, "build_opener", build)
    assert lmstudio._default_opener() is not None
    assert any(isinstance(handler, _RejectRedirects) for handler in seen)


def test_request_body_uses_the_shared_strict_contract() -> None:
    data = json.loads(request_body(CONFIG, 80, PAYLOAD))
    assert data["model"] == "local-model" and data["max_tokens"] == 80
    assert data["reasoning_effort"] == "none"
    assert data["temperature"] == 0
    assert data["stream"] is False and data["response_format"]["type"] == "json_schema"
    assert data["response_format"]["json_schema"]["strict"] is True
    assert data["messages"][0]["role"] == "system"
    assert "An eddy spun" in data["messages"][1]["content"]
    assert "one to four words" in data["messages"][0]["content"]
    assert "only when needed" in data["messages"][0]["content"]
    assert "Español (es)" in data["messages"][0]["content"]
    choices = data["response_format"]["json_schema"]["schema"]["properties"]["records"][
        "items"
    ]["anyOf"]
    assert list(choices[0]["properties"]) == ["id", "skip", "gloss"]
    assert choices[0]["properties"]["skip"] == {"const": True}
    assert choices[0]["properties"]["gloss"] == {"type": "null"}
    assert list(choices[1]["properties"]) == ["id", "skip", "gloss"]
    assert choices[1]["properties"]["skip"] == {"const": False}
    assert choices[1]["properties"]["gloss"]["maxLength"] == 48
    discovered = json.loads(
        request_body(
            CONFIG, 80, {"task": "discover", "excerpt": "An eddy spun.", "level": "A1"}
        )
    )
    assert (
        "expressions"
        in discovered["response_format"]["json_schema"]["schema"]["properties"]
    )
    assert "one to four words" not in discovered["messages"][0]["content"]


def test_budgeted_dispatch_uses_local_zero_price_budget() -> None:
    seen: list[tuple[dict[str, object], float]] = []

    def send(body: bytes, timeout: float) -> ResponsesReply:
        seen.append((json.loads(body), timeout))
        return ResponsesReply('{"records":[]}', 3, 2, "local")

    dispatch = LMStudio(CONFIG, send=send).budgeted_dispatch(budget())
    assert dispatch(PAYLOAD) == '{"records":[]}'
    assert seen[0][0]["model"] == CONFIG.model and 0 < seen[0][1] <= 10
    assert dispatch.provider_requests() == 1  # type: ignore[attr-defined]
    dispatch({"task": "discover", "excerpt": "An eddy spun.", "level": "A1"})
    with pytest.raises(BudgetExceeded):
        dispatch(PAYLOAD)


class Response:
    def __init__(self, body: bytes) -> None:
        self.body = body
        self.headers = Message()
        self.headers["x-request-id"] = "header-id"

    def __enter__(self) -> "Response":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self, _: int) -> bytes:
        return self.body


def complete(content: object = '{"records":[]}') -> bytes:
    return json.dumps(
        {
            "id": "local-response",
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 4, "completion_tokens": 2},
        }
    ).encode()


def test_transport_uses_optional_bearer_auth_and_parses_chat_completion() -> None:
    seen: dict[str, Any] = {}

    def open_request(request: Request, timeout: float) -> Response:
        seen.update(url=request.full_url, headers=request.headers, timeout=timeout)
        return Response(complete())

    result = LMStudio(CONFIG, opener=open_request).budgeted_dispatch(budget())(PAYLOAD)
    assert result == '{"records":[]}'
    assert seen["url"] == CONFIG.chat_completions_url and 0 < seen["timeout"] <= 10
    assert seen["headers"]["Authorization"] == "Bearer secret"


def test_transport_omits_authorization_without_a_token() -> None:
    seen: dict[str, Any] = {}

    def open_request(request: Request, timeout: float) -> Response:
        seen.update(headers=request.headers, timeout=timeout)
        return Response(complete())

    LMStudio(LMStudioConfig(model="local"), opener=open_request).budgeted_dispatch(
        budget()
    )(PAYLOAD)
    assert "Authorization" not in seen["headers"]


@pytest.mark.parametrize(
    "body",
    [
        b"{",
        b"[]",
        complete(False),
        json.dumps({"choices": []}).encode(),
        json.dumps({"choices": [{"message": {"content": "x"}}], "usage": {}}).encode(),
    ],
)
def test_rejects_malformed_chat_responses(body: bytes) -> None:
    def open_request(_: Request, *, timeout: float) -> Response:
        return Response(body)

    with pytest.raises(ProviderError):
        LMStudio(LMStudioConfig(model="local"), opener=open_request).budgeted_dispatch(
            budget()
        )(PAYLOAD)


def test_rejects_invalid_chat_choice_and_usage() -> None:
    for body in (
        b'{"choices":[false]}',
        b'{"choices":[{"message":{"content":"ok"}}],"usage":[]}',
    ):
        with pytest.raises(ProviderError):
            LMStudio(
                LMStudioConfig(model="local"),
                opener=lambda _, timeout, response_body=body: Response(response_body),
            ).budgeted_dispatch(budget())(PAYLOAD)


def test_accepts_chat_completion_without_usage_or_string_id() -> None:
    body = b'{"id":4,"choices":[{"message":{"content":"ok"}}]}'
    result = LMStudio(
        LMStudioConfig(model="local"), opener=lambda _, timeout: Response(body)
    ).budgeted_dispatch(budget())(PAYLOAD)
    assert result == "ok"


def test_enforces_request_response_size_and_timeout() -> None:
    client = LMStudio(
        CONFIG, send=lambda body, timeout: ResponsesReply("ok", None, None, None)
    )
    with pytest.raises(ProviderError, match="request exceeds"):
        client._send_with_timeout(b"x" * (MAX_RESPONSE_BYTES + 1), 1)
    with pytest.raises(ProviderError, match="timed out"):
        client._send_with_timeout(b"{}", 0)
    oversized = LMStudio(
        CONFIG,
        opener=lambda _, timeout: Response(b"x" * (MAX_RESPONSE_BYTES + 1)),
    )
    with pytest.raises(ProviderError, match="response exceeds"):
        oversized._send_with_timeout(b"{}", 1)


def test_transport_errors_do_not_disclose_book_text_or_token() -> None:
    def failed(_: Request, *, timeout: float) -> Response:
        raise HTTPError("http://127.0.0.1", 500, "book text", Message(), None)

    with pytest.raises(ProviderError, match="request failed") as received:
        LMStudio(CONFIG, opener=failed).budgeted_dispatch(budget())(PAYLOAD)
    assert "eddy" not in str(received.value) and "secret" not in str(received.value)


def test_lists_models_without_requiring_a_selected_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GLOSSLEAF_LMSTUDIO_MODEL", raising=False)
    monkeypatch.setenv("LM_API_TOKEN", "private-token")
    seen: dict[str, Any] = {}

    def open_request(request: Request, timeout: float) -> Response:
        seen.update(url=request.full_url, headers=request.headers, timeout=timeout)
        return Response(
            json.dumps(
                {
                    "data": [
                        {"id": "chat-model"},
                        {"id": "embed-model", "type": "embeddings"},
                        {"id": "text-embedding-nomic-embed-text-v1.5"},
                    ]
                }
            ).encode()
        )

    assert list_models(opener=open_request) == ("chat-model",)
    assert seen["url"] == "http://127.0.0.1:1234/v1/models"
    assert seen["headers"]["Authorization"] == "Bearer private-token"
    assert seen["timeout"] == 10


def test_discovery_and_chat_use_the_same_permitted_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base_url = "http://host.docker.internal:1234/v1"
    monkeypatch.setenv("GLOSSLEAF_LMSTUDIO_BASE_URL", base_url)
    seen: list[str] = []

    def discover(request: Request, timeout: float) -> Response:
        seen.append(request.full_url)
        assert timeout == 10
        return Response(b'{"data":[{"id":"chat-model"}]}')

    def chat(request: Request, timeout: float) -> Response:
        seen.append(request.full_url)
        assert timeout > 0
        return Response(complete())

    assert list_models(opener=discover) == ("chat-model",)
    LMStudio(
        LMStudioConfig.from_environment("chat-model"), opener=chat
    ).budgeted_dispatch(budget())(PAYLOAD)
    assert seen == [f"{base_url}/models", f"{base_url}/chat/completions"]


@pytest.mark.parametrize(
    "body",
    [
        b"{",
        b"[]",
        b'{"data":[{}]}',
        b'{"data":[{"id":"same"},{"id":"same"}]}',
    ],
)
def test_model_discovery_rejects_invalid_or_unusable_lists(body: bytes) -> None:
    def open_request(_: Request, *, timeout: float) -> Response:
        return Response(body)

    with pytest.raises(ProviderError):
        list_models(opener=open_request)


def test_model_discovery_allows_an_empty_server() -> None:
    def open_request(_: Request, *, timeout: float) -> Response:
        return Response(b'{"data":[]}')

    assert list_models(opener=open_request) == ()


def test_model_discovery_rejects_oversized_and_invalid_entries() -> None:
    for body in (
        b"x" * (MAX_RESPONSE_BYTES + 1),
        b'{"data":[false]}',
        b'{"data":[{"id":"chat\nmodel"}]}',
    ):
        with pytest.raises(ProviderError):
            list_models(
                opener=lambda _, timeout, response_body=body: Response(response_body)
            )


def test_model_discovery_redacts_errors() -> None:
    def failed(_: Request, *, timeout: float) -> Response:
        raise HTTPError("http://127.0.0.1", 503, "private book text", Message(), None)

    with pytest.raises(ProviderError, match="model discovery failed") as received:
        list_models(opener=failed)
    assert "private" not in str(received.value)
