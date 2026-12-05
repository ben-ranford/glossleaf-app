import json
from dataclasses import replace
from typing import Any

import pytest

from glossleaf.contextual import (
    GlossRequest,
    SourceTerm,
    resolve_passage,
    source_tokens,
)

REQUEST = GlossRequest("define", "es", "B2", "provider", "example")
TERMS = (
    SourceTerm("The Title.xhtml#0", "eddy", "current"),
    SourceTerm("The Title.xhtml#1", "silt", "river_sediment", "fine mud", "en"),
)
TEXT = "An eddy stirred the silt."


def row(alias: str, text: str | None) -> dict[str, object]:
    return {"id": alias, "gloss": text, "skip": text is None}


class Replies:
    def __init__(self, *replies: object) -> None:
        self.replies = iter(replies)
        self.sent: list[dict[str, object]] = []

    def __call__(self, payload: dict[str, object]) -> str:
        self.sent.append(payload)
        reply = next(self.replies)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, str):
            return reply
        return json.dumps({"records": reply})


def accept(text: str) -> bool:
    return text != "wrong script"


def test_repair_only_failed_aliases_and_cache_accepted_hints() -> None:
    replies = Replies(
        [row("w1", "swirl"), row("w2", "a"), row("w2", "b"), row("invented", "x")],
        [row("w1", "change accepted hint"), row("w2", "<markup>")],
        [row("w2", "fine mud")],
    )
    cache: dict[str, str] = {}
    found = resolve_passage(
        TEXT, TERMS, REQUEST, cache=cache, valid_script=accept, dispatch=replies
    )
    assert found.glosses == {
        TERMS[0].identifier: "swirl",
        TERMS[1].identifier: "fine mud",
    }
    assert not found.skipped and found.requests == 3
    assert replies.sent[1]["errors"] == {"w2": "duplicate ID"}
    assert replies.sent[2]["terms"] == [{"id": "w2", "phrase": "silt"}]
    assert replies.sent[0]["language"] == "en"
    assert "Title" not in json.dumps(replies.sent) and "markup" not in json.dumps(
        replies.sent
    )
    assert len(cache) == 2 and all(len(key) == 64 for key in cache)
    same = resolve_passage(
        TEXT,
        TERMS,
        replace(REQUEST, language="ja"),
        cache=cache,
        valid_script=accept,
        dispatch=replies,
    )
    assert same.glosses == found.glosses and not same.requests


@pytest.mark.parametrize(
    "bad",
    [
        "!",
        "x" * 64001,
        "[]",
        '{"records": {}}',
        '{"records": [], "records": []}',
        [None, {"id": 1}],
        [row("w7", "unknown")],
        [{"id": "w1", "skip": 1, "gloss": None}],
        [{"id": "w1", "gloss": "x"}],
        [{"id": "w1", "gloss": "x", "skip": True}],
        [row("w1", "wrong script")],
        [row("w1", " leading")],
        [row("w1", "x" * 49)],
        [row("w1", "line\nbreak")],
        [row("w1", "\u202eabc")],
    ],
)
def test_invalid_responses_exhaust_repairs_and_use_only_local_glosses(bad: Any) -> None:
    result = resolve_passage(
        TEXT,
        TERMS,
        REQUEST,
        cache={},
        valid_script=accept,
        dispatch=Replies(bad, bad, bad),
    )
    assert result.requests == 3
    assert result.glosses == {TERMS[1].identifier: "fine mud"}
    assert set(result.skipped) == {TERMS[0].identifier}


def test_provider_failure_and_explicit_skip() -> None:
    result = resolve_passage(
        TEXT,
        TERMS,
        replace(REQUEST, hint_type="translate"),
        cache={},
        valid_script=accept,
        dispatch=Replies(OSError("private error")),
    )
    assert not result.glosses and set(result.skipped.values()) == {
        "provider unavailable"
    }
    cache: dict[str, str] = {}
    result = resolve_passage(
        TEXT,
        TERMS,
        REQUEST,
        cache=cache,
        valid_script=accept,
        dispatch=Replies([row("w1", None), row("w2", None)]),
    )
    assert (
        not result.glosses
        and not cache
        and set(result.skipped.values()) == {"provider skipped"}
    )


def test_cache_isolated_by_context_and_output_preferences() -> None:
    cache: dict[str, str] = {}
    for settings, excerpt in (
        (REQUEST, TEXT),
        (replace(REQUEST, hint_type="translate"), TEXT),
        (replace(REQUEST, colloquialisms=True), TEXT),
        (replace(REQUEST, model="other"), TEXT),
        (REQUEST, TEXT + " A stone fell."),
    ):
        found = resolve_passage(
            excerpt,
            TERMS[:1],
            settings,
            cache=cache,
            valid_script=accept,
            dispatch=Replies([row("w1", "water swirl")]),
        )
        assert found.requests == 1
    assert len(cache) == 5
    cache.update(dict.fromkeys(cache, "<old>"))
    found = resolve_passage(
        TEXT,
        TERMS[:1],
        REQUEST,
        cache=cache,
        valid_script=accept,
        dispatch=Replies([row("w1", "swirl")]),
    )
    assert found.requests == 1


def test_preflight_and_source_token_limits() -> None:
    assert source_tokens("abcd é猫!") == 5
    for excerpt, terms, limit in (
        (TEXT, TERMS, 0),
        (TEXT, TERMS, 1),
        (" " * 10000, (), 400),
        (TEXT, (SourceTerm("id", "other", "sense"),), 400),
        (TEXT, TERMS * 2, 400),
    ):
        with pytest.raises(ValueError):
            resolve_passage(
                excerpt,
                terms,
                REQUEST,
                source_token_limit=limit,
                cache={},
                valid_script=accept,
                dispatch=Replies(),
            )
    result = resolve_passage(
        TEXT,
        (),
        REQUEST,
        source_token_limit=source_tokens(TEXT),
        cache={},
        valid_script=accept,
        dispatch=Replies(),
    )
    assert not result.requests


def test_dense_passage_retries_smaller_batches_after_truncation() -> None:
    terms = [SourceTerm(str(n), f"term{n}", "sense") for n in range(24)]
    sizes = []

    def dispatch(payload: dict[str, object]) -> str:
        records = payload["terms"]
        assert isinstance(records, list)
        sizes.append(len(records))
        if len(records) > 2:
            return '{"records": ['
        return json.dumps({"records": [row(item["id"], "hint") for item in records]})

    result = resolve_passage(
        " ".join(t.phrase for t in terms),
        terms,
        REQUEST,
        cache={},
        valid_script=accept,
        dispatch=dispatch,
    )
    assert result.glosses == {t.identifier: "hint" for t in terms}
    assert result.requests == len(sizes) and max(sizes) == 8 and min(sizes) == 2
