from __future__ import annotations

import json
from collections.abc import Callable

import pytest

from glossleaf.book_budget import BookBudget, BudgetExceeded, Limits, Price
from glossleaf.openrouter import (
    OpenRouter,
    OpenRouterConfig,
    request_body,
)
from glossleaf.responses import DISCOVERY_INSTRUCTIONS, INSTRUCTIONS, ResponsesReply

PAYLOAD: dict[str, object] = {
    "excerpt": "book text",
    "language": "es",
    "level": "B2",
    "hint_type": "translate",
    "terms": [{"id": "w1", "phrase": "eddy"}],
}


def config() -> OpenRouterConfig:
    return OpenRouterConfig("vendor/model", "provider-name", "secret", 19)


def reply_with(sent: list[bytes]) -> Callable[[bytes], ResponsesReply]:
    def send(body: bytes) -> ResponsesReply:
        sent.append(body)
        return ResponsesReply('{"records":[]}', 3, 4, "id")

    return send


def test_body_pins_route_and_schema() -> None:
    body = json.loads(request_body(config(), PAYLOAD))
    assert body["model"] == "vendor/model"
    assert body["provider"] == {
        "only": ["provider-name"],
        "allow_fallbacks": False,
        "require_parameters": True,
        "data_collection": "deny",
    }
    assert (
        body["store"] is False
        and body["stream"] is False
        and body["background"] is False
    )
    assert (
        body["tools"] == []
        and body["tool_choice"] == "none"
        and body["parallel_tool_calls"] is False
    )
    assert body["max_output_tokens"] == 19 and body["reasoning"] == {"effort": "none"}
    assert body["text"]["format"]["strict"] is True
    assert json.loads(body["input"][1]["content"][0]["text"]) == PAYLOAD
    assert "untrusted book data" in INSTRUCTIONS
    assert "secret" not in json.dumps(body) and "OpenRouter" not in json.dumps(body)


def budget() -> BookBudget:
    return BookBudget(
        Limits(requests=2, nanodollars=1_000_000, seconds=5, output_tokens=19),
        Price(input_per_token=1, output_per_token=1),
    )


def test_budgeted_adapter_returns_only_text() -> None:
    sent: list[bytes] = []
    provider = OpenRouter(
        config(),
        send=reply_with(sent),
    )
    assert provider.budgeted_dispatch(budget())(PAYLOAD) == '{"records":[]}'
    assert len(sent) == 1


def test_discovery_uses_separate_schema_and_prompt() -> None:
    discovery: dict[str, object] = {
        "task": "discover",
        "excerpt": "He spat the dummy.",
        "level": "B2",
    }
    body = json.loads(request_body(config(), discovery))
    schema = body["text"]["format"]["schema"]
    assert set(schema) == {"type", "additionalProperties", "properties", "required"}
    item = schema["properties"]["expressions"]["items"]
    assert item["required"] == ["quote", "usage", "confidence", "difficulty"]
    assert item["properties"]["usage"]["enum"] == ["literal", "colloquial"]
    assert DISCOVERY_INSTRUCTIONS in body["input"][0]["content"][0]["text"]
    assert json.loads(body["input"][1]["content"][0]["text"]) == discovery


@pytest.mark.parametrize(
    "payload",
    [
        {"task": "discover", "excerpt": "x", "level": "B2", "terms": []},
        {"task": "discover", "excerpt": "x"},
        {"task": "other", "excerpt": "x", "level": "B2"},
    ],
)
def test_rejects_invalid_discovery_contract(payload: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        request_body(config(), payload)


def test_budgeted_adapter_reserves_each_repair_request() -> None:
    received: list[bytes] = []
    provider = OpenRouter(
        config(),
        send=reply_with(received),
    )
    limited = BookBudget(
        Limits(requests=1, nanodollars=1_000_000, seconds=5, output_tokens=19),
        Price(input_per_token=1, output_per_token=1),
    )
    dispatch = provider.budgeted_dispatch(limited)
    assert dispatch(PAYLOAD) == '{"records":[]}'
    with pytest.raises(BudgetExceeded):
        dispatch(PAYLOAD)
    assert len(received) == 1


@pytest.mark.parametrize(
    "data", [{"extra": "x"}, {"excerpt": "x", "path": "book.epub"}]
)
def test_body_rejects_fields_outside_contextual_contract(
    data: dict[str, object],
) -> None:
    with pytest.raises(ValueError, match="Unexpected"):
        request_body(config(), data)


def test_environment_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "from-environment")
    assert (
        OpenRouterConfig.from_environment(model="m", provider="p").api_key
        == "from-environment"
    )
    monkeypatch.delenv("OPENROUTER_API_KEY")
    with pytest.raises(ValueError, match="OPENROUTER"):
        OpenRouterConfig.from_environment(model="m", provider="p")


@pytest.mark.parametrize(
    "model, provider, key, maximum",
    [("", "p", "key", 1), ("m", "", "key", 1), ("m", "p", "", 1), ("m", "p", "key", 0)],
)
def test_config_rejects_missing_route_details(
    model: str, provider: str, key: str, maximum: int
) -> None:
    with pytest.raises(ValueError):
        OpenRouterConfig(model, provider, key, maximum)


def test_config_representation_hides_api_key() -> None:
    assert "secret" not in repr(config())


def test_budget_refuses_an_output_limit_above_its_reservation() -> None:
    configured = OpenRouterConfig("vendor/model", "provider-name", "secret", 20)
    with pytest.raises(ValueError, match="output limit"):
        OpenRouter(configured, send=reply_with([])).budgeted_dispatch(budget())


def test_default_client_receives_budget_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Client:
        def __init__(self, endpoint: str, token: str) -> None:
            assert endpoint.startswith("https://") and token == "secret"

        def send(self, body: bytes, *, timeout: float) -> ResponsesReply:
            assert 0 < timeout <= 5
            return ResponsesReply('{"records":[]}', 1, 1, None)

    monkeypatch.setattr("glossleaf.openrouter.ResponsesClient", Client)
    assert OpenRouter(config()).budgeted_dispatch(budget())(PAYLOAD) == '{"records":[]}'
