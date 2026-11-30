"""The explicit local LM Studio route for Advanced Glossleaf hints."""

from __future__ import annotations

import json
import os
import ssl
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network, ip_address
from typing import Any, Protocol, cast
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
from glossleaf.contextual import MAX_HINT_LENGTH
from glossleaf.locales import locale_for
from glossleaf.responses import (
    MAX_RESPONSE_BYTES,
    ProviderError,
    ResponsesReply,
    request_document,
)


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
    """Return a direct local transport that never follows redirects or proxies."""
    return cast(
        _Open,
        build_opener(
            ProxyHandler({}),
            _RejectRedirects(),
            HTTPHandler(),
            HTTPSHandler(context=ssl.create_default_context()),
        ).open,
    )


def _permitted_host(host: str) -> bool:
    if host in {"host.docker.internal", "localhost"}:
        return True
    try:
        address = ip_address(host)
    except ValueError:
        return False
    if address.is_loopback:
        return True
    if isinstance(address, IPv4Address):
        return any(
            address in network
            for network in (
                IPv4Network("10.0.0.0/8"),
                IPv4Network("172.16.0.0/12"),
                IPv4Network("192.168.0.0/16"),
            )
        )
    return isinstance(address, IPv6Address) and address in IPv6Network("fc00::/7")


def _local_base_url(value: str) -> str:
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError as exc:
        raise ValueError("Use a permitted LM Studio base URL ending in /v1.") from exc
    if (
        parts.scheme not in {"http", "https"}
        or parts.hostname is None
        or not _permitted_host(parts.hostname)
        or parts.username is not None
        or parts.password is not None
        or port is None
        or not 1 <= port <= 65535
        or parts.path.rstrip("/") != "/v1"
        or parts.query
        or parts.fragment
    ):
        raise ValueError("Use a permitted LM Studio base URL ending in /v1.")
    return f"{parts.scheme}://{parts.netloc}/v1"


@dataclass(frozen=True)
class LMStudioConfig:
    """A local LM Studio model and endpoint, without stored credentials."""

    base_url: str = "http://127.0.0.1:1234/v1"
    model: str = ""
    api_token: str = field(default="", repr=False)

    def __post_init__(self) -> None:
        model = self.model.strip()
        if not model:
            raise ValueError("Configure GLOSSLEAF_LMSTUDIO_MODEL for Advanced mode.")
        if model != self.model or not model.isprintable():
            raise ValueError(
                "Use a printable LM Studio model ID without surrounding space."
            )
        object.__setattr__(self, "base_url", _local_base_url(self.base_url))

    @property
    def chat_completions_url(self) -> str:
        return f"{self.base_url}/chat/completions"

    @classmethod
    def from_environment(cls, model: str | None = None) -> LMStudioConfig:
        return cls(
            os.environ.get("GLOSSLEAF_LMSTUDIO_BASE_URL", "http://127.0.0.1:1234/v1"),
            os.environ.get("GLOSSLEAF_LMSTUDIO_MODEL", "") if model is None else model,
            os.environ.get("LM_API_TOKEN", ""),
        )


def request_body(
    config: LMStudioConfig, output_tokens: int, payload: dict[str, object]
) -> bytes:
    """Build a bounded LM Studio Chat Completions request from the shared contract."""
    document = request_document(config.model, output_tokens, payload)
    system, user = cast(list[dict[str, object]], document["input"])
    text = cast(dict[str, object], document["text"])
    format_ = cast(dict[str, object], text["format"])
    schema = deepcopy(cast(dict[str, object], format_["schema"]))
    system_content = cast(list[dict[str, str]], system["content"])[0]["text"]
    if payload.get("task") != "discover":
        language = locale_for(cast(str, payload["language"]))
        system_content += (
            " For each hint: use one to four words and no more than "
            f"{MAX_HINT_LENGTH} characters. The language field selects "
            f"{language.autonym} ({language.tag}); write the gloss in that language "
            "and script, not the excerpt language. Do not repeat the source headword. "
            "Set skip false only when gloss has a value; otherwise set skip true and "
            "gloss null. Examples: "
            '{"id":"sample-a","gloss":"portable light","skip":false}; '
            '{"id":"sample-c","gloss":"便携灯","skip":false}; '
            '{"id":"sample-b","gloss":null,"skip":true}. '
        )
        properties = cast(dict[str, object], schema["properties"])
        records = cast(dict[str, object], properties["records"])
        records["items"] = {
            "anyOf": [
                {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "id": {"type": "string"},
                        "gloss": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": MAX_HINT_LENGTH,
                        },
                        "skip": {"const": False},
                    },
                    "required": ["id", "gloss", "skip"],
                },
                {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "id": {"type": "string"},
                        "gloss": {"type": "null"},
                        "skip": {"const": True},
                    },
                    "required": ["id", "gloss", "skip"],
                },
            ]
        }
    body = {
        "model": config.model,
        "stream": False,
        "max_tokens": output_tokens,
        "reasoning_effort": "none",
        "temperature": 0,
        "messages": [
            {
                "role": "system",
                "content": system_content,
            },
            {
                "role": "user",
                "content": cast(list[dict[str, str]], user["content"])[0]["text"],
            },
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": format_["name"],
                "strict": format_["strict"],
                "schema": schema,
            },
        },
    }
    return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()


def _integer(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _reply(raw: bytes, request_id: str | None) -> ResponsesReply:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise ProviderError("LM Studio returned invalid JSON.") from exc
    if not isinstance(data, dict):
        raise ProviderError("LM Studio returned an invalid response.")
    choices = data.get("choices")
    if not isinstance(choices, list) or len(choices) != 1:
        raise ProviderError("LM Studio returned an invalid response.")
    choice = choices[0]
    if not isinstance(choice, dict) or not isinstance(choice.get("message"), dict):
        raise ProviderError("LM Studio returned an invalid response.")
    text = choice["message"].get("content")
    if not isinstance(text, str):
        raise ProviderError("LM Studio returned an invalid response.")
    usage = data.get("usage")
    if usage is not None and not isinstance(usage, dict):
        raise ProviderError("LM Studio returned invalid token usage.")
    input_tokens = _integer(usage.get("prompt_tokens")) if usage else None
    output_tokens = _integer(usage.get("completion_tokens")) if usage else None
    if usage is not None and (input_tokens is None or output_tokens is None):
        raise ProviderError("LM Studio returned invalid token usage.")
    response_id = data.get("id")
    return ResponsesReply(
        text,
        input_tokens,
        output_tokens,
        response_id if isinstance(response_id, str) else request_id,
    )


def list_models(*, opener: Callable[..., Any] | None = None) -> tuple[str, ...]:
    """Return selectable non-embedding model IDs from the configured local server."""
    base_url = _local_base_url(
        os.environ.get("GLOSSLEAF_LMSTUDIO_BASE_URL", "http://127.0.0.1:1234/v1")
    )
    request = Request(
        f"{base_url}/models",
        headers=_headers(os.environ.get("LM_API_TOKEN", "")),
        method="GET",
    )
    open_request = cast(_Open, opener or _default_opener())
    try:
        with open_request(request, timeout=10) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise ProviderError("LM Studio returned an oversized response.")
    except ProviderError:
        raise
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        raise ProviderError(
            "LM Studio model discovery failed. Start the local server and check its "
            "URL and token."
        ) from exc
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise ProviderError("LM Studio returned invalid model data.") from exc
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        raise ProviderError("LM Studio returned invalid model data.")
    models: list[str] = []
    for entry in data["data"]:
        if not isinstance(entry, dict):
            raise ProviderError("LM Studio returned invalid model data.")
        identifier = entry.get("id")
        kind = entry.get("type")
        if (
            not isinstance(identifier, str)
            or not identifier
            or identifier != identifier.strip()
            or not identifier.isprintable()
        ):
            raise ProviderError("LM Studio returned invalid model data.")
        if (
            isinstance(kind, str) and kind.lower() in {"embedding", "embeddings"}
        ) or identifier.lower().startswith("text-embedding-"):
            continue
        models.append(identifier)
    if len(models) != len(set(models)):
        raise ProviderError("LM Studio returned duplicate model IDs.")
    return tuple(models)


def _headers(config: LMStudioConfig | str) -> dict[str, str]:
    headers = {"Accept": "application/json"}
    token = config.api_token if isinstance(config, LMStudioConfig) else config
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


class LMStudio:
    """Adapt one local LM Studio model to Glossleaf's strict hint contract."""

    def __init__(
        self,
        config: LMStudioConfig,
        *,
        send: Callable[[bytes, float], ResponsesReply] | None = None,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        self.config = config
        self._send = send
        self._open: _Open | None
        if send is not None:
            self._open = None
        else:
            self._open = cast(
                _Open,
                opener or _default_opener(),
            )

    def budgeted_dispatch(
        self, budget: BookBudget
    ) -> Callable[[dict[str, object]], str]:
        def dispatch(payload: dict[str, object]) -> str:
            body = request_body(self.config, budget.limits.output_tokens, payload)

            def transport(data: bytes, timeout: float) -> Reply:
                reply = self._send_with_timeout(data, timeout)
                return Reply(reply.text, reply.input_tokens, reply.output_tokens)

            return budget.send(body, transport)

        setattr(dispatch, "provider_requests", lambda: budget.dispatched)  # noqa: B010
        return dispatch

    def _send_with_timeout(self, body: bytes, timeout: float) -> ResponsesReply:
        if len(body) > MAX_RESPONSE_BYTES:
            raise ProviderError("The request exceeds the provider size limit.")
        if timeout <= 0:
            raise ProviderError("The provider request timed out.")
        if self._send is not None:
            return self._send(body, timeout)
        assert self._open is not None
        headers = {"Content-Type": "application/json", **_headers(self.config)}
        request = Request(
            self.config.chat_completions_url, data=body, method="POST", headers=headers
        )
        try:
            with self._open(request, timeout=timeout) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
                if len(raw) > MAX_RESPONSE_BYTES:
                    raise ProviderError("The provider response exceeds the size limit.")
                request_id = cast(_Headers, response.headers).get("x-request-id")
                return _reply(raw, request_id)
        except ProviderError:
            raise
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            raise ProviderError("The provider request failed.") from exc
