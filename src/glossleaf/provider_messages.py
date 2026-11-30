"""Bounded Anthropic Messages and Ollama Chat provider adapters."""

from __future__ import annotations

import json
import os
import ssl
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, cast
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import (
    HTTPHandler,
    HTTPRedirectHandler,
    HTTPSHandler,
    ProxyHandler,
    Request,
    build_opener,
)

from glossleaf.book_budget import BookBudget, Reply
from glossleaf.lmstudio import _permitted_host
from glossleaf.responses import MAX_RESPONSE_BYTES, ProviderError, request_document

ANTHROPIC_MESSAGES_URL = "https://api.anthropic.com/v1/messages"


class _Response(Protocol):
    headers: object

    def __enter__(self) -> _Response: ...

    def __exit__(self, *args: object) -> None: ...

    def read(self, amount: int = -1) -> bytes: ...


class _Headers(Protocol):
    def get(self, name: str, default: object = None) -> str | None: ...


class _Open(Protocol):
    def __call__(self, request: Request, timeout: float) -> _Response: ...


class _RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> Request | None:
        return None


def _default_opener() -> _Open:
    return cast(
        _Open,
        build_opener(
            ProxyHandler({}),
            _RejectRedirects(),
            HTTPHandler(),
            HTTPSHandler(context=ssl.create_default_context()),
        ).open,
    )


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ValueError(f"Configure {name} for Advanced mode.")
    return value


def _ollama_base_url(value: str) -> str:
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError as exc:
        raise ValueError("Use a permitted Ollama base URL.") from exc
    if (
        parts.scheme not in {"http", "https"}
        or parts.hostname is None
        or not _permitted_host(parts.hostname)
        or parts.username is not None
        or parts.password is not None
        or port is None
        or not 1 <= port <= 65535
        or parts.path not in {"", "/"}
        or parts.query
        or parts.fragment
    ):
        raise ValueError("Use a permitted Ollama base URL.")
    return f"{parts.scheme}://{parts.netloc}"


@dataclass(frozen=True)
class AnthropicConfig:
    model: str
    api_key: str = field(repr=False)

    @classmethod
    def from_environment(cls) -> AnthropicConfig:
        return cls(
            _required("GLOSSLEAF_ANTHROPIC_MODEL"), _required("ANTHROPIC_API_KEY")
        )


@dataclass(frozen=True)
class OllamaConfig:
    model: str
    base_url: str = "http://127.0.0.1:11434"

    def __post_init__(self) -> None:
        object.__setattr__(self, "base_url", _ollama_base_url(self.base_url))

    @classmethod
    def from_environment(cls) -> OllamaConfig:
        return cls(
            _required("GLOSSLEAF_OLLAMA_MODEL"),
            os.environ.get("GLOSSLEAF_OLLAMA_BASE_URL", "http://127.0.0.1:11434"),
        )

    @property
    def chat_url(self) -> str:
        return f"{self.base_url}/api/chat"


def _message_parts(document: dict[str, object]) -> tuple[str, str, dict[str, object]]:
    input_ = cast(list[dict[str, object]], document["input"])
    system = cast(list[dict[str, str]], input_[0]["content"])[0]["text"]
    user = cast(list[dict[str, str]], input_[1]["content"])[0]["text"]
    format_ = cast(
        dict[str, object], cast(dict[str, object], document["text"])["format"]
    )
    return system, user, format_


def _anthropic_body(
    model: str, output_tokens: int, payload: dict[str, object]
) -> bytes:
    system, user, format_ = _message_parts(
        request_document(model, output_tokens, payload)
    )
    return json.dumps(
        {
            "model": model,
            "max_tokens": output_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "output_config": {
                "format": {
                    "type": "json_schema",
                    "schema": format_["schema"],
                }
            },
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()


def _ollama_body(model: str, output_tokens: int, payload: dict[str, object]) -> bytes:
    system, user, format_ = _message_parts(
        request_document(model, output_tokens, payload)
    )
    return json.dumps(
        {
            "model": model,
            "stream": False,
            "think": False,
            "format": format_["schema"],
            "options": {"num_predict": output_tokens, "temperature": 0},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()


def _integer(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _decode(raw: bytes) -> dict[str, object]:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise ProviderError("The provider returned invalid JSON.") from exc
    if not isinstance(data, dict):
        raise ProviderError("The provider returned an invalid response.")
    return data


def _anthropic_reply(raw: bytes, request_id: str | None) -> Reply:
    data = _decode(raw)
    content = data.get("content")
    if not isinstance(content, list):
        raise ProviderError("The provider returned an invalid response.")
    texts = [
        block.get("text")
        for block in content
        if isinstance(block, dict) and block.get("type") == "text"
    ]
    usage = data.get("usage")
    if (
        data.get("stop_reason") != "end_turn"
        or len(texts) != 1
        or not isinstance(texts[0], str)
        or not isinstance(usage, dict)
        or (input_tokens := _integer(usage.get("input_tokens"))) is None
        or (output_tokens := _integer(usage.get("output_tokens"))) is None
    ):
        raise ProviderError("The provider returned an invalid response.")
    return Reply(texts[0], input_tokens, output_tokens)


def _ollama_reply(raw: bytes, request_id: str | None) -> Reply:
    data = _decode(raw)
    message = data.get("message")
    if (
        data.get("done") is not True
        or not isinstance(message, dict)
        or not isinstance(message.get("content"), str)
    ):
        raise ProviderError("The provider returned an invalid response.")
    input_tokens = _integer(data.get("prompt_eval_count"))
    output_tokens = _integer(data.get("eval_count"))
    if (input_tokens is None) != (output_tokens is None):
        raise ProviderError("The provider returned invalid token usage.")
    return Reply(message["content"], input_tokens, output_tokens)


class _Client:
    def __init__(
        self,
        endpoint: str,
        headers: dict[str, str],
        parse: Callable[[bytes, str | None], Reply],
        *,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        self.endpoint = endpoint
        self.headers = headers
        self.parse = parse
        self._open = cast(_Open, opener or _default_opener())

    def send(self, body: bytes, timeout: float) -> Reply:
        if len(body) > MAX_RESPONSE_BYTES:
            raise ProviderError("The request exceeds the provider size limit.")
        if timeout <= 0:
            raise ProviderError("The provider request timed out.")
        request = Request(
            self.endpoint,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                **self.headers,
            },
        )
        try:
            with self._open(request, timeout=timeout) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
                if len(raw) > MAX_RESPONSE_BYTES:
                    raise ProviderError("The provider response exceeds the size limit.")
                request_id = cast(_Headers, response.headers).get("x-request-id")
                return self.parse(raw, request_id)
        except ProviderError:
            raise
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            raise ProviderError("The provider request failed.") from exc


def messages_dispatch(
    provider: Literal["anthropic", "ollama"], budget: BookBudget
) -> tuple[Callable[[dict[str, object]], str], str]:
    """Build one bounded, environment-configured Messages or Chat dispatcher."""
    if provider == "anthropic":
        anthropic = AnthropicConfig.from_environment()
        body = _anthropic_body
        client = _Client(
            ANTHROPIC_MESSAGES_URL,
            {"x-api-key": anthropic.api_key, "anthropic-version": "2023-06-01"},
            _anthropic_reply,
        )
        model = anthropic.model
        label = model
    elif provider == "ollama":
        ollama = OllamaConfig.from_environment()
        body = _ollama_body
        client = _Client(ollama.chat_url, {}, _ollama_reply)
        model = ollama.model
        label = f"{ollama.base_url}#{model}"
    else:
        raise ValueError("Unsupported Messages provider.")

    def dispatch(payload: dict[str, object]) -> str:
        request = body(model, budget.limits.output_tokens, payload)
        return budget.send(request, client.send)

    setattr(dispatch, "provider_requests", lambda: budget.dispatched)  # noqa: B010
    return dispatch, label
