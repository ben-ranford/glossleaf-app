"""The explicit, non-fallback OpenRouter route for Advanced Glossleaf hints."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import dataclass, field

from glossleaf.book_budget import BookBudget, Reply
from glossleaf.responses import ResponsesClient, ResponsesReply, request_document

OPENROUTER_RESPONSES_URL = "https://openrouter.ai/api/v1/responses"


@dataclass(frozen=True)
class OpenRouterConfig:
    """A fully pinned route. It has no automatic provider fallback."""

    model: str
    provider: str
    api_key: str = field(repr=False)
    max_output_tokens: int = 160

    def __post_init__(self) -> None:
        if not self.model or not self.provider:
            raise ValueError("OpenRouter requires a model and provider.")
        if not self.api_key:
            raise ValueError("OpenRouter requires OPENROUTER_API_KEY.")
        if self.max_output_tokens <= 0:
            raise ValueError("max_output_tokens must be positive.")

    @classmethod
    def from_environment(
        cls, *, model: str, provider: str, max_output_tokens: int = 160
    ) -> OpenRouterConfig:
        return cls(
            model, provider, os.environ.get("OPENROUTER_API_KEY", ""), max_output_tokens
        )


def request_body(config: OpenRouterConfig, payload: dict[str, object]) -> bytes:
    """Build a strict, stateless request without client book metadata."""
    body = request_document(config.model, config.max_output_tokens, payload)
    body.update(
        {
            "provider": {
                "only": [config.provider],
                "allow_fallbacks": False,
                "require_parameters": True,
                "data_collection": "deny",
            }
        }
    )
    return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


class OpenRouter:
    """Adapt Glossleaf contextual requests to one explicitly configured route."""

    def __init__(
        self,
        config: OpenRouterConfig,
        *,
        send: Callable[[bytes], ResponsesReply] | None = None,
    ) -> None:
        self.config = config
        self._client = (
            None
            if send is not None
            else ResponsesClient(OPENROUTER_RESPONSES_URL, config.api_key)
        )
        self._send = send

    def budgeted_dispatch(
        self, budget: BookBudget
    ) -> Callable[[dict[str, object]], str]:
        """Return the only production dispatch path for this cloud provider.

        The book reservation happens before every request, including targeted
        repairs. A timeout retains its reservation inside ``BookBudget``.
        """

        if self.config.max_output_tokens > budget.limits.output_tokens:
            raise ValueError("The configured output limit exceeds the book limit.")

        def dispatch(payload: dict[str, object]) -> str:
            body = request_body(self.config, payload)

            def send(body: bytes, timeout: float) -> Reply:
                response = self._send_with_timeout(body, timeout)
                return Reply(
                    response.text, response.input_tokens, response.output_tokens
                )

            return budget.send(body, send)

        setattr(dispatch, "provider_requests", lambda: budget.dispatched)  # noqa: B010
        return dispatch

    def _send_with_timeout(self, body: bytes, timeout: float) -> ResponsesReply:
        if self._client is not None:
            return self._client.send(body, timeout=timeout)
        assert self._send is not None
        return self._send(body)
