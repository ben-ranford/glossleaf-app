import json
from dataclasses import replace
from typing import Any

import pytest

from glossleaf.book_budget import BookBudget, BudgetExceeded, Limits, Price
from glossleaf.foundry import AzureFoundry, FoundryConfig
from glossleaf.responses import ResponsesReply

CONFIG = FoundryConfig(
    "https://resource.openai.azure.com/", "gloss-deployment", "private-key"
)


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://resource",
        "https://u:p@resource",
        "https://user@resource",
        "https:///path",
        "https://resource/other",
        "https://resource?q=q",
        "https://resource#fragment",
    ],
)
def test_rejects_ambiguous_endpoints(endpoint: str) -> None:
    with pytest.raises(ValueError):
        replace(CONFIG, endpoint=endpoint)


def test_env_and_secret_handling(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "AZURE_OPENAI_ENDPOINT", "https://resource.services.ai.azure.com/openai/v1/"
    )
    monkeypatch.setenv("GLOSSLEAF_AZURE_DEPLOYMENT", "gloss-deployment")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "private-key")
    monkeypatch.delenv("AZURE_OPENAI_ACCESS_TOKEN", raising=False)
    config = FoundryConfig.from_environment()
    assert (
        config.responses_url
        == "https://resource.services.ai.azure.com/openai/v1/responses"
    )
    assert config.auth == "api-key" and "private-key" not in repr(config)
    monkeypatch.setenv("AZURE_OPENAI_ACCESS_TOKEN", "token")
    with pytest.raises(ValueError):
        FoundryConfig.from_environment()
    monkeypatch.delenv("AZURE_OPENAI_API_KEY")
    assert FoundryConfig.from_environment().auth == "bearer"
    monkeypatch.delenv("AZURE_OPENAI_ACCESS_TOKEN")
    with pytest.raises(ValueError):
        FoundryConfig.from_environment()
    with pytest.raises(ValueError):
        replace(CONFIG, auth=invalid_auth())


def invalid_auth() -> Any:
    return "basic"


def test_azure_wire_format_and_budget() -> None:
    seen = []

    def send(data: bytes, timeout: float) -> ResponsesReply:
        assert 0 < timeout <= 10
        body = json.loads(data)
        assert body["model"] == "gloss-deployment" and body["max_output_tokens"] == 180
        assert body["stream"] is False and body["text"]["format"]["strict"]
        assert "provider" not in body and b"private-key" not in data
        seen.append(body["text"]["format"]["schema"])
        return ResponsesReply('{"records":[]}', 4, 3, "id")

    dispatch = AzureFoundry(CONFIG, send=send).budgeted_dispatch(
        BookBudget(Limits(2, 100000, 10, 180), Price(1, 2))
    )
    assert dispatch({"excerpt": "Plain text."}) == '{"records":[]}'
    dispatch({"task": "discover", "excerpt": "Plain text.", "level": "A1"})
    assert "records" in seen[0]["properties"] and "expressions" in seen[1]["properties"]
    with pytest.raises(BudgetExceeded):
        dispatch({})


def test_key_auth_passes_through_to_client(monkeypatch: pytest.MonkeyPatch) -> None:
    called = []

    class Client:
        def __init__(self, endpoint: str, token: str, *, auth: str):
            called.append((endpoint, token, auth))

        def send(self, body: bytes, *, timeout: float) -> ResponsesReply:
            return ResponsesReply("ok", 1, 1, None)

    monkeypatch.setattr("glossleaf.foundry.ResponsesClient", Client)
    dispatch = AzureFoundry(CONFIG).budgeted_dispatch(
        BookBudget(Limits(1, 100000, 1, 50), Price(1, 2))
    )
    assert dispatch({}) == "ok"
    assert called == [(CONFIG.responses_url, "private-key", "api-key")]


def test_transport_uses_the_configured_azure_key_header() -> None:
    from urllib.request import Request

    from glossleaf.responses import ProviderError, ResponsesClient

    def capture(request: Request, timeout: float) -> None:
        assert request.get_header("Api-key") == "example-key"
        assert request.get_header("Authorization") is None
        raise TimeoutError

    client = ResponsesClient(
        CONFIG.responses_url, "example-key", auth="api-key", opener=capture
    )
    with pytest.raises(ProviderError):
        client.send(b"{}")
