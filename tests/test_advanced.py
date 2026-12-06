import json
from dataclasses import replace
from typing import Any

import pytest
from lxml import etree
from test_render import publication

from glossleaf.advanced import (
    _boundaries,
    _expression_candidate,
    _passages,
    _slot_position,
    advanced_cache_identity,
    build_provider_dispatch,
    resolve_advanced,
    script_validator,
)
from glossleaf.book_budget import BudgetExceeded
from glossleaf.expressions import Expression
from glossleaf.lmstudio import LMStudio
from glossleaf.render import TextSlot, apply_plan, plan_book
from glossleaf.responses import ResponsesClient, ResponsesReply
from glossleaf.selection import (
    AdvancedSettings,
    Profile,
    Provider,
    profile_from_settings,
)


def _profile(**advanced: Any) -> Profile:
    return Profile(
        schema_version=3,
        reading_level="A1",
        advanced=AdvancedSettings(enabled=True, **advanced),
    )


def _records(payload: dict[str, object]) -> str:
    if payload.get("task") == "discover":
        return json.dumps({"expressions": []})
    terms = payload["terms"]
    assert isinstance(terms, list)
    return json.dumps(
        {
            "records": [
                {"id": term["id"], "gloss": f"context {term['phrase']}", "skip": False}
                for term in terms
            ]
        }
    )


def test_requires_an_explicit_opt_in_and_keeps_normal_plan_offline() -> None:
    book = publication("<body><p>An eddy spun in the water.</p></body>")
    offline = plan_book(book, Profile(schema_version=2, reading_level="A1"))
    assert len(offline.candidates) == 1
    with pytest.raises(ValueError, match="not enabled"):
        resolve_advanced(
            book, offline, dispatch=_records, valid_script=lambda _: True, model="test"
        )


def test_contextual_result_reuses_validated_plan_and_cache() -> None:
    book = publication(
        "<body><p>An eddy in the water. "
        + "water " * 70
        + "The silt in the river.</p></body>"
    )
    plan = plan_book(book, _profile())
    calls: list[dict[str, object]] = []

    def dispatch(payload: dict[str, object]) -> str:
        calls.append(payload)
        return _records(payload)

    cache: dict[str, str] = {}
    first = resolve_advanced(
        book,
        plan,
        dispatch=dispatch,
        valid_script=lambda _: True,
        cache=cache,
        model="test-model",
    )
    assert first.requests == 1 and first.resolved == len(first.plan.candidates)
    assert {candidate.hint.text for candidate in first.plan.candidates} == {
        "context eddy",
        "context silt",
    }
    assert "control.xhtml" not in json.dumps(calls)
    assert all("w1" in json.dumps(call) for call in calls)
    second = resolve_advanced(
        book,
        plan,
        dispatch=dispatch,
        valid_script=lambda _: True,
        cache=cache,
        model="test-model",
    )
    assert second.requests == 0 and len(calls) == 1
    apply_plan(book, first.plan)


@pytest.mark.parametrize(
    "limits",
    [{"density": "sparse"}, {"max_hints": 1}, {"density": "dense", "max_hints": 1}],
)
def test_only_validated_hints_use_reader_limits(limits: dict[str, Any]) -> None:
    book = publication(
        "<body><p>We were outmaneuvered.</p><p>They obfuscated the record "
        "and the issue was ineluctable.</p></body>"
    )
    first_chapter = book.entries[book.chapters[0]]
    book.entries["subsequent.xhtml"] = replace(
        first_chapter,
        data=first_chapter.data.replace(
            b"<p>We were outmaneuvered.</p><p>They obfuscated the record "
            b"and the issue was ineluctable.</p>",
            b"<p>They were recalcitrant.</p>",
        ),
    )
    book = replace(book, chapters=(*book.chapters, "subsequent.xhtml"))
    profile = replace(_profile(), reading_level="B1", **limits)
    plan = plan_book(book, profile)
    assert [item.hint.word for item in plan.candidates] == [
        "outmaneuvered",
        "obfuscated",
        "ineluctable",
        "recalcitrant",
    ]
    attempts: list[str] = []

    def dispatch(payload: dict[str, object]) -> str:
        terms = payload["terms"]
        assert isinstance(terms, list)
        attempts.extend(term["phrase"] for term in terms)
        if terms[0]["phrase"] == "outmaneuvered":
            return json.dumps(
                {"records": [{"id": terms[0]["id"], "gloss": None, "skip": True}]}
            )
        return _records(payload)

    result = resolve_advanced(book, plan, dispatch=dispatch, model="test-model")

    assert [item.hint.word for item in result.plan.candidates] == ["obfuscated"]
    assert attempts == ["outmaneuvered", "obfuscated", "ineluctable"]
    assert result.omission_reason_counts == {
        "provider_skipped": 1,
        "selection_limit": 2,
    }


def test_bad_response_omits_hints_and_never_changes_source() -> None:
    book = publication("<body><p>An eddy in the water.</p></body>")
    plan = plan_book(book, _profile())
    plan = replace(
        plan,
        candidates=tuple(
            replace(candidate, hint=replace(candidate.hint, text=""))
            for candidate in plan.candidates
        ),
    )
    original = dict(book.entries)
    result = resolve_advanced(
        book,
        plan,
        dispatch=lambda _: (
            '{"records": [{"id": "invented", "gloss": "<tag>", "skip": false}]}'
        ),
        valid_script=lambda _: True,
        model="test-model",
    )
    assert result.resolved == 0 and result.omitted == 1 and result.requests == 3
    assert result.omission_reason_counts == {"unavailable_or_invalid": 1}
    assert book.entries == original


def test_colloquial_quote_and_nonoverlapping_word_both_get_hints() -> None:
    book = publication(
        "<body><p>He spat the dummy when the eddy changed the rules "
        "in the river.</p></body>"
    )
    plan = plan_book(book, _profile(colloquialisms=True))
    calls: list[dict[str, object]] = []

    def dispatch(payload: dict[str, object]) -> str:
        calls.append(payload)
        if payload.get("task") == "discover":
            return json.dumps(
                {
                    "expressions": [
                        {
                            "quote": "spat the dummy",
                            "usage": "colloquial",
                            "confidence": "high",
                            "difficulty": "C1",
                        }
                    ]
                }
            )
        return _records(payload)

    result = resolve_advanced(
        book, plan, dispatch=dispatch, valid_script=lambda _: True, model="test-model"
    )
    assert [candidate.hint.word for candidate in result.plan.candidates] == [
        "spat the dummy",
        "eddy",
    ]
    assert result.plan.candidates[0].hint.text == "context spat the dummy"
    assert [item.get("task") for item in calls] == ["discover", None]
    assert (result.requests, result.discoveries, result.skipped_count) == (2, 1, 2)
    assert result.omission_reason_counts == {"overlapping_or_clipped": 2}


def test_budget_rejection_does_not_count_a_provider_request() -> None:
    book = publication("<body><p>An eddy in water.</p></body>")
    plan = plan_book(book, _profile())
    plan = replace(
        plan,
        candidates=tuple(
            replace(item, hint=replace(item.hint, text="")) for item in plan.candidates
        ),
    )

    def blocked(_: dict[str, object]) -> str:
        raise OSError("budget")

    result = resolve_advanced(book, plan, dispatch=blocked, model="test-model")
    assert (result.provider_requests, result.accepted_count, result.skipped_count) == (
        0,
        0,
        1,
    )


def test_provider_transport_count_overrides_local_success_count() -> None:
    book = publication("<body><p>An eddy spun in water.</p></body>")
    plan = plan_book(book, _profile())
    count = 7

    def dispatch(payload: dict[str, object]) -> str:
        nonlocal count
        count += 1
        return _records(payload)

    setattr(dispatch, "provider_requests", lambda: count)  # noqa: B010
    result = resolve_advanced(book, plan, dispatch=dispatch, model="test-model")
    assert result.requests == 1


def test_advanced_profile_validation() -> None:
    with pytest.raises(ValueError, match="source_token_limit"):
        _profile(source_token_limit=401)
    with pytest.raises(ValueError, match="provider"):
        _profile(provider="other")
    values = (
        ("request_limit", "3"),
        ("time_limit_seconds", 1.5),
        ("cost_limit_nanodollars", True),
    )
    for name, value in values:
        with pytest.raises(ValueError, match="integers"):
            _profile(**{name: value})
    profile = _profile()
    assert profile.advanced is not None
    assert (
        replace(profile, advanced=replace(profile.advanced, enabled=False)).advanced
        is not None
    )
    plan = plan_book(publication("<body><p>An eddy spun in water.</p></body>"), profile)
    assert advanced_cache_identity(plan, model="deployment-a")[:2] == (
        "openrouter",
        "deployment-a",
    )
    with pytest.raises(ValueError, match="model"):
        advanced_cache_identity(plan, model="")
    with pytest.raises(ValueError, match="model"):
        resolve_advanced(
            book=publication("<body><p>x</p></body>"),
            plan=plan,
            dispatch=lambda _: "",
            model="",
        )
    disabled = replace(profile, advanced=AdvancedSettings())
    disabled_plan = plan_book(
        publication("<body><p>An eddy spun in water.</p></body>"), disabled
    )
    with pytest.raises(ValueError, match="not enabled"):
        advanced_cache_identity(disabled_plan, model="deployment-a")
    with pytest.raises(ValueError, match="unknown advanced"):
        profile_from_settings(
            {
                "schema_version": 3,
                "reading_level": "A1",
                "advanced": {"enabled": True, "api_key": "secret"},
            }
        )


def test_script_validator_rejects_the_wrong_writing_system() -> None:
    assert script_validator("en")("short English hint")
    assert not script_validator("en")("قصير")
    assert script_validator("ar")("تلميح قصير")
    assert not script_validator("ar")("short hint")
    assert script_validator("zh-Hans")("简短提示")


def test_long_group_is_sent_as_bounded_contiguous_passages() -> None:
    filler = "water " * 450
    text = f"An eddy in water. {filler}The silt in the river."
    book = publication(f"<body><p>{text}</p></body>")
    plan = plan_book(book, _profile(source_token_limit=40))
    passages: list[str] = []

    def dispatch(payload: dict[str, object]) -> str:
        excerpt = payload["excerpt"]
        assert isinstance(excerpt, str)
        passages.append(excerpt)
        return _records(payload)

    result = resolve_advanced(
        book, plan, dispatch=dispatch, valid_script=lambda _: True, model="test-model"
    )
    assert result.resolved == len(plan.candidates)
    assert len(passages) == len(plan.candidates)
    assert all(len(passage) < len(text) for passage in passages)


def test_passage_boundaries_and_expression_slots_preserve_exact_spans() -> None:
    text = "supercalifragilisticexpialidocious ordinary"
    passages = _passages(text, 2)
    assert "".join(passage.text for passage in passages) == text
    assert all(len(passage.text) for passage in passages)
    slot = TextSlot(etree.Element("span"), "text", "spat the dummy")
    profile = _profile(colloquialisms=True)
    plan = plan_book(publication("<body><p>x</p></body>"), profile)
    candidate = _expression_candidate(
        Expression(0, len(slot.value), slot.value, "C1"),
        "chapter.xhtml",
        0,
        [slot],
        plan,
    )
    assert candidate.hint.end == len(slot.value)
    assert _slot_position(len(slot.value), [slot]) == (0, len(slot.value))
    following = TextSlot(etree.Element("span"), "text", " again")
    assert _boundaries([slot, following]) == (len(slot.value),)
    assert _slot_position(len(slot.value), [slot, following]) == (1, 0)
    with pytest.raises(ValueError, match="outside"):
        _slot_position(len(slot.value) + len(following.value) + 1, [slot, following])
    with pytest.raises(ValueError, match="crosses"):
        _expression_candidate(
            Expression(0, len(slot.value) + 1, f"{slot.value}x", "C1"),
            "chapter.xhtml",
            0,
            [slot],
            plan,
        )


def test_local_provider_uses_its_own_budget_and_cache_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from glossleaf.advanced import build_provider_dispatch

    book = publication("<body><p>An eddy spun in the water.</p></body>")
    plan = plan_book(book, _profile(provider="lmstudio"))
    monkeypatch.setenv("GLOSSLEAF_LMSTUDIO_MODEL", "reader-model")
    monkeypatch.setenv("GLOSSLEAF_LMSTUDIO_BASE_URL", "http://127.0.0.1:1234/v1")
    monkeypatch.delenv("GLOSSLEAF_LMSTUDIO_OUTPUT_TOKENS", raising=False)
    dispatch, identity = build_provider_dispatch(plan)
    assert callable(dispatch)
    assert identity == "http://127.0.0.1:1234/v1#reader-model"

    monkeypatch.setenv("GLOSSLEAF_LMSTUDIO_BASE_URL", "http://127.0.0.1:4321/v1")
    _, other_identity = build_provider_dispatch(plan)
    assert other_identity != identity
    monkeypatch.setenv("GLOSSLEAF_LMSTUDIO_OUTPUT_TOKENS", "0")
    with pytest.raises(ValueError, match="GLOSSLEAF_LMSTUDIO_OUTPUT_TOKENS"):
        build_provider_dispatch(plan)


@pytest.mark.parametrize("request_limit", [None, 2])
def test_lmstudio_resolves_entire_book_by_default_and_honors_explicit_limits(
    monkeypatch: pytest.MonkeyPatch, request_limit: int | None
) -> None:
    monkeypatch.delenv("GLOSSLEAF_LMSTUDIO_BASE_URL", raising=False)
    monkeypatch.delenv("GLOSSLEAF_LMSTUDIO_OUTPUT_TOKENS", raising=False)
    passages = (
        ("An eddy in water.", ("eddy",)),
        ("Silt in the river.", ("Silt",)),
        ("A lantern lit the tent.", ("lantern", "lit", "tent")),
        ("It was narrow.", ("narrow",)),
    )
    book = publication(
        "<body>" + "".join(f"<p>{text}</p>" for text, _ in passages) + "</body>"
    )
    plan = plan_book(
        book, _profile(provider="lmstudio", model="reader", request_limit=request_limit)
    )
    # Empty glosses require the provider, exposing any silent book limit.
    plan = replace(
        plan,
        candidates=tuple(
            replace(candidate, hint=replace(candidate.hint, text=""))
            for candidate in plan.candidates
        ),
    )
    excerpts: list[str] = []

    def send(client: LMStudio, body: bytes, timeout: float) -> ResponsesReply:
        assert timeout == 60
        payload = json.loads(json.loads(body)["messages"][1]["content"])
        excerpts.append(payload["excerpt"])
        return ResponsesReply(_records(payload), 10, 5, None)

    monkeypatch.setattr(LMStudio, "_send_with_timeout", send)
    dispatch, model = build_provider_dispatch(plan)
    result = resolve_advanced(book, plan, dispatch=dispatch, model=model)

    expected = passages[:request_limit]
    assert [candidate.hint.word for candidate in result.plan.candidates] == [
        word for _, words in expected for word in words
    ]
    assert result.provider_requests == len(expected)
    assert excerpts == [text for text, _ in expected]


@pytest.mark.parametrize(
    "settings",
    [
        {"provider": "foundry", "model": "a"},
        {"provider": "lmstudio", "model": ""},
        {"provider": "lmstudio", "model": " spaced "},
        {"provider": "lmstudio", "model": "multiline\nvalue"},
        {"provider": "lmstudio", "model": 12},
    ],
)
def test_invalid_profile_model(settings: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="model ID"):
        _profile(**settings)


def test_profile_model_overrides_operator_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from glossleaf.advanced import build_provider_dispatch

    monkeypatch.setenv("GLOSSLEAF_LMSTUDIO_MODEL", "default")
    monkeypatch.delenv("GLOSSLEAF_LMSTUDIO_BASE_URL", raising=False)
    plan = plan_book(
        publication("<body><p>x</p></body>"),
        _profile(provider="lmstudio", model="selected"),
    )
    assert build_provider_dispatch(plan)[1].endswith("#selected")


@pytest.mark.parametrize(
    ("provider", "endpoint"),
    [
        ("openai", "https://api.openai.com/v1/responses"),
        ("azureopenai", "https://reading.openai.azure.com/openai/v1/responses"),
        ("foundry", "https://reading.services.ai.azure.com/openai/v1/responses"),
    ],
)
def test_configured_responses_route_dispatches_stateless_messages(
    monkeypatch: pytest.MonkeyPatch, provider: Provider, endpoint: str
) -> None:
    prefix = f"GLOSSLEAF_{provider.upper()}"
    for suffix in (
        "INPUT_NANOUSD_PER_TOKEN",
        "OUTPUT_NANOUSD_PER_TOKEN",
        "NANOUSD_PER_REQUEST",
    ):
        monkeypatch.setenv(f"{prefix}_{suffix}", "1")
    monkeypatch.setenv(f"{prefix}_OUTPUT_TOKENS", "120")
    monkeypatch.setenv(f"{prefix}_INPUT_NANOUSD_PER_TOKEN", "3000")
    cap = f"{prefix}_BOOK_COST_LIMIT_NANODOLLARS"
    monkeypatch.delenv(cap, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "operator-key")
    monkeypatch.setenv("GLOSSLEAF_OPENAI_MODEL", "reader-model")
    monkeypatch.setenv("GLOSSLEAF_AZUREOPENAI_API_KEY", "azure-key")
    monkeypatch.delenv("GLOSSLEAF_AZUREOPENAI_ACCESS_TOKEN", raising=False)
    monkeypatch.setenv("GLOSSLEAF_AZUREOPENAI_DEPLOYMENT", "reader-model")
    monkeypatch.setenv(
        "GLOSSLEAF_AZUREOPENAI_ENDPOINT", "https://reading.openai.azure.com"
    )
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "foundry-key")
    monkeypatch.delenv("AZURE_OPENAI_ACCESS_TOKEN", raising=False)
    monkeypatch.setenv("GLOSSLEAF_AZURE_DEPLOYMENT", "reader-model")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://reading.services.ai.azure.com")

    def send(client: ResponsesClient, body: bytes, *, timeout: float) -> ResponsesReply:
        document = json.loads(body)
        assert client.endpoint == endpoint
        assert 0 < timeout <= 60
        assert document["model"] == "reader-model"
        assert document["store"] is False
        assert document["max_output_tokens"] == 120
        assert document["text"]["format"]["strict"] is True
        assert "reasoning" not in document
        assert b"operator-key" not in body and b"azure-key" not in body
        return ResponsesReply('{"records":[]}', 10, 3, "id")

    monkeypatch.setattr(ResponsesClient, "send", send)
    book = publication("<body><p>An eddy spun in the water.</p></body>")
    plan = plan_book(book, _profile(provider=provider))
    dispatch, _ = build_provider_dispatch(plan)
    with pytest.raises(BudgetExceeded, match="estimated cost limit"):
        dispatch({"excerpt": "An eddy."})

    monkeypatch.setenv(cap, "20000000")
    dispatch, model = build_provider_dispatch(plan)
    assert model == "reader-model"
    for _ in range(4):
        assert dispatch({"excerpt": "An eddy."}) == '{"records":[]}'
    assert dispatch.provider_requests() == 4  # type: ignore[attr-defined]
    if provider == "openai":
        monkeypatch.delenv("GLOSSLEAF_OPENAI_MODEL")
        with pytest.raises(ValueError, match="Configure a model"):
            build_provider_dispatch(plan)


@pytest.mark.parametrize(
    ("provider", "model_var", "identity"),
    [
        ("anthropic", "GLOSSLEAF_ANTHROPIC_MODEL", "reader-model"),
        ("ollama", "GLOSSLEAF_OLLAMA_MODEL", "http://127.0.0.1:11434#reader-model"),
    ],
)
def test_messages_providers_require_operator_configuration(
    monkeypatch: pytest.MonkeyPatch, provider: Provider, model_var: str, identity: str
) -> None:
    prefix = f"GLOSSLEAF_{provider.upper()}"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "operator-key")
    monkeypatch.delenv("GLOSSLEAF_OLLAMA_BASE_URL", raising=False)
    for suffix in (
        "INPUT_NANOUSD_PER_TOKEN",
        "OUTPUT_NANOUSD_PER_TOKEN",
        "NANOUSD_PER_REQUEST",
    ):
        monkeypatch.setenv(f"{prefix}_{suffix}", "1")
    monkeypatch.setenv(f"{prefix}_OUTPUT_TOKENS", "120")
    book = publication("<body><p>An eddy spun in the water.</p></body>")
    plan = plan_book(book, _profile(provider=provider))
    monkeypatch.delenv(model_var, raising=False)
    with pytest.raises(ValueError, match=model_var):
        build_provider_dispatch(plan)
    monkeypatch.setenv(model_var, "reader-model")
    _, label = build_provider_dispatch(plan)
    assert label == identity


def test_reprocess_retains_valid_graded_hints_and_reevaluates_unlisted() -> None:
    book = publication(
        "<body><p>She would not relinquish her seat.</p>"
        "<p>The timekeeper checked the clock. The aggrieved runner left.</p>"
        "<p>Her notes were meticulous.</p></body>"
    )
    plan = plan_book(
        book,
        replace(
            _profile(), reading_level="B2", hint_type="translate", language="zh-Hans"
        ),
    )
    identifiers = {item.hint.word: item.id for item in plan.candidates}
    prior = {
        identifiers["relinquish"]: "放弃",
        identifiers["timekeeper"]: "计时员",
        identifiers["meticulous"]: "wrong script",
    }
    translated = {
        "timekeeper": None,
        "aggrieved": "受委屈的",
        "meticulous": "一丝不苟的",
    }
    attempts: list[list[str]] = []
    progress: list[tuple[int, int, int]] = []

    def dispatch(payload: dict[str, object]) -> str:
        terms = payload["terms"]
        assert isinstance(terms, list)
        attempts.append([term["phrase"] for term in terms])
        return json.dumps(
            {
                "records": [
                    {
                        "id": term["id"],
                        "gloss": translated[term["phrase"]],
                        "skip": translated[term["phrase"]] is None,
                    }
                    for term in terms
                ]
            }
        )

    result = resolve_advanced(
        book,
        plan,
        dispatch=dispatch,
        model="test-model",
        prior_hints=prior,
        progress=lambda completed, total, retained: progress.append(
            (completed, total, retained)
        ),
    )

    assert attempts == [["timekeeper", "aggrieved"], ["meticulous"]]
    assert {item.hint.word: item.hint.text for item in result.plan.candidates} == {
        "relinquish": "放弃",
        "aggrieved": "受委屈的",
        "meticulous": "一丝不苟的",
    }
    assert result.retained == 1
    assert result.fallbacks == 0
    assert result.omission_reason_counts == {"provider_skipped": 1}
    assert progress == [(1, 3, 1), (2, 3, 1), (3, 3, 1)]


@pytest.mark.parametrize("transport_error", [False, True])
def test_reprocess_falls_back_to_previous_gloss_only_when_provider_fails(
    transport_error: bool,
) -> None:
    book = publication(
        "<body><p>The timekeeper looked away.</p>"
        "<p>The aggrieved runner left.</p></body>"
    )
    plan = plan_book(
        book,
        replace(
            _profile(), reading_level="B2", hint_type="translate", language="zh-Hans"
        ),
    )
    identifiers = {item.hint.word: item.id for item in plan.candidates}
    attempts = 0

    def dispatch(payload: dict[str, object]) -> str:
        nonlocal attempts
        attempts += 1
        if transport_error:
            raise OSError("model unavailable")
        return '{"records": []}'

    result = resolve_advanced(
        book,
        plan,
        dispatch=dispatch,
        model="test-model",
        prior_hints={
            identifiers["timekeeper"]: "计时员",
            identifiers["aggrieved"]: "wrong script",
        },
    )

    assert attempts == (2 if transport_error else 6)
    assert {item.hint.word: item.hint.text for item in result.plan.candidates} == {
        "timekeeper": "计时员",
    }
    assert result.retained == 0
    assert result.fallbacks == 1
    assert result.omission_reason_counts == {"unavailable_or_invalid": 1}


@pytest.mark.parametrize(
    "limits, expected, omitted",
    [
        ({"max_hints": 2}, ["relinquish", "aggrieved"], 1),
        ({"density": "sparse"}, ["relinquish"], 2),
    ],
)
def test_reprocess_manual_limits_apply_to_retained_hints_and_new_hints(
    limits: dict[str, Any],
    expected: list[str],
    omitted: int,
) -> None:
    book = publication(
        "<body><p>She would not relinquish her seat.</p>"
        "<p>Water was cold.</p>"
        "<p>The aggrieved runner left. Her answer sounded evasive.</p></body>"
    )
    plan = plan_book(book, replace(_profile(), reading_level="B2", **limits))
    old = next(item for item in plan.candidates if item.hint.word == "relinquish")
    progress: list[tuple[int, int, int]] = []
    result = resolve_advanced(
        book,
        plan,
        dispatch=_records,
        model="test-model",
        prior_hints={old.id: "give up"},
        progress=lambda completed, total, retained: progress.append(
            (completed, total, retained)
        ),
    )

    assert [item.hint.word for item in result.plan.candidates] == expected
    assert result.retained == 1
    assert result.omission_reason_counts == {"selection_limit": omitted}
    assert progress == [(1, 2, 1), (2, 2, 1)]


def test_reprocess_reuses_only_the_prior_occurrence_of_a_repeated_word() -> None:
    book = publication(
        "<body><p>She would not relinquish her seat.</p><p>"
        + "water " * 140
        + "</p><p>She will relinquish the title next week.</p></body>"
    )
    plan = plan_book(book, replace(_profile(), reading_level="B2"))
    first, second = [item for item in plan.candidates if item.hint.word == "relinquish"]
    calls: list[dict[str, object]] = []

    def dispatch(payload: dict[str, object]) -> str:
        calls.append(payload)
        return _records(payload)

    result = resolve_advanced(
        book,
        plan,
        dispatch=dispatch,
        model="test-model",
        prior_hints={first.id: "give up the seat"},
    )

    assert {item.id: item.hint.text for item in result.plan.candidates} == {
        first.id: "give up the seat",
        second.id: "context relinquish",
    }
    assert result.retained == 1
    assert len(calls) == 1 and "title next week" in str(calls[0]["excerpt"])


def test_reprocess_retains_a_trusted_hint_across_excerpt_boundaries() -> None:
    book = publication("<body><p>She would not relinquish her seat.</p></body>")
    profile = replace(_profile(source_token_limit=2), reading_level="B2")
    plan = plan_book(book, profile)
    (item,) = plan.candidates

    def unexpected(_: dict[str, object]) -> str:
        pytest.fail("A retained hint should not require a model call")

    result = resolve_advanced(
        book,
        plan,
        dispatch=unexpected,
        model="test-model",
        prior_hints={item.id: "give up"},
    )

    assert result.plan.candidates[0].hint.text == "give up"
    assert result.retained == 1
    assert not result.fallbacks and not result.omitted
