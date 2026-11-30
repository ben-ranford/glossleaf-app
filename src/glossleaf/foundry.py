"""Contextual hints from an explicitly configured Azure AI Foundry deployment."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import urlsplit

from glossleaf.book_budget import BookBudget
from glossleaf.responses import ResponsesClient, ResponsesReply, responses_dispatch


@dataclass(frozen=True)
class FoundryConfig:
    endpoint: str
    deployment: str
    credential: str = field(repr=False)
    auth: Literal["api-key", "bearer"] = "api-key"

    responses_url: str = field(init=False)

    def _response_endpoint(self) -> str:
        parts = urlsplit(self.endpoint)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or parts.path.rstrip("/") not in ("", "/openai/v1")
            or parts.query
            or parts.fragment
        ):
            raise ValueError(
                "Use the HTTPS resource endpoint for the Foundry deployment."
            )
        return f"https://{parts.netloc}/openai/v1/responses"

    def __post_init__(self) -> None:
        if not self.deployment.strip() or not self.credential.strip():
            raise ValueError("Configure the Foundry deployment and its credential.")
        if self.auth not in ("api-key", "bearer"):
            raise ValueError("Invalid Foundry authentication method.")
        object.__setattr__(self, "responses_url", self._response_endpoint())

    @classmethod
    def from_environment(cls, *, azure_openai: bool = False) -> FoundryConfig:
        prefix = "GLOSSLEAF_AZUREOPENAI" if azure_openai else "AZURE_OPENAI"
        deployment = (
            "GLOSSLEAF_AZUREOPENAI_DEPLOYMENT"
            if azure_openai
            else "GLOSSLEAF_AZURE_DEPLOYMENT"
        )
        key = os.environ.get(f"{prefix}_API_KEY", "")
        bearer = os.environ.get(f"{prefix}_ACCESS_TOKEN", "")
        if key and bearer:
            raise ValueError("Configure one Azure authentication method.")
        return cls(
            os.environ.get(f"{prefix}_ENDPOINT", ""),
            os.environ.get(deployment, ""),
            key or bearer,
            "api-key" if key else "bearer",
        )


class AzureFoundry:
    def __init__(
        self,
        config: FoundryConfig,
        *,
        send: Callable[[bytes, float], ResponsesReply] | None = None,
    ) -> None:
        self.config = config
        if send is None:
            client = ResponsesClient(
                config.responses_url, config.credential, auth=config.auth
            )
            self._send: Callable[[bytes, float], ResponsesReply] = (
                lambda body, timeout: client.send(body, timeout=timeout)
            )
        else:
            self._send = send

    def budgeted_dispatch(
        self, budget: BookBudget
    ) -> Callable[[dict[str, object]], str]:
        return responses_dispatch(self.config.deployment, budget, self._send)
