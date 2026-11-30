import json
from typing import Any

import pytest

from glossleaf.expressions import discover, prefer_phrases


def record(quote: str = "spat the dummy", **fields: Any) -> dict[str, object]:
    return {
        "quote": quote,
        "difficulty": "C1",
        "usage": "colloquial",
        "confidence": "high",
        **fields,
    }


def check(text: str, proposals: object, **kwargs: Any) -> list[str]:
    calls = []

    def transport(payload: dict[str, object]) -> str:
        calls.append(payload)
        if isinstance(proposals, OSError):
            raise proposals
        return (
            proposals
            if isinstance(proposals, str)
            else json.dumps({"expressions": proposals})
        )

    result = discover(
        text,
        dispatch=transport,
        **{
            "reading_level": "A1",
            "known_words": (),
            "inline_boundaries": (),
            "enabled": True,
            **kwargs,
        },
    )
    assert len(calls) == int(kwargs.get("enabled", True))
    assert all(text[x.start : x.end] == x.quote for x in result)
    return [x.quote for x in result]


def test_opt_in_and_engine_owned_positions() -> None:
    text = "He spat the dummy when they changed the rules. Then he bailed."
    proposals = [record(), record("bailed")]
    assert check(text, proposals, enabled=False) == []
    assert check(text, proposals) == ["spat the dummy", "bailed"]
    assert check(text, proposals, known_words={"SPAT THE DUMMY", "bailed"}) == []
    assert check(text, proposals, known_words={"dummy"}) == ["bailed"]
    assert check(text, proposals, reading_level="C1") == []
    assert check(text, proposals, inline_boundaries=[3, 17]) == [
        "spat the dummy",
        "bailed",
    ]
    assert check(text, proposals, inline_boundaries=[4]) == ["bailed"]


@pytest.mark.parametrize(
    "text,proposals",
    [
        ("The baby spat the dummy.", [record(usage="literal")]),
        ("He spat the dummy twice: spat the dummy.", [record()]),
        ("No match.", [record()]),
        ("Someone bailed.", [record("bail")]),
        ("Someone bailed.", [record("ailed")]),
        ("He spat the dummy.", [record(confidence="low"), record("")]),
        ("He spat the dummy.", [record(), record()]),
        ("He spat the dummy.", [record(difficulty="99")]),
        ("He spat the dummy.", [{"quote": "spat the dummy", "offset": 3}]),
        ("He spat the dummy.", [record("spat\nthe dummy"), record("<tag>")]),
        ("He spat the dummy.", [record(" spat the dummy"), record(".")]),
        ("He spat the dummy.", [None, record(quote="x" * 101)]),
        ("Hello.", [record("hello")] * 33),
        ("Hello.", "x" * 64001),
        ("Hello.", "!"),
        ("Hello.", '{"expressions": false}'),
        ("Hello.", '{"unexpected": []}'),
        ("Hello.", OSError("private diagnostics")),
    ],
)
def test_rejects_unverified_suggestions(text: str, proposals: object) -> None:
    assert check(text, proposals) == []


def test_excerpt_cap() -> None:
    with pytest.raises(ValueError, match="limit"):
        check("A long passage.", [], source_token_limit=1)


def test_resolve_overlaps_preserves_reading_order() -> None:
    spans = [(3, 7), (6, 12), (3, 17), (0, 2), (17, 19), (3, 17)]
    assert prefer_phrases(spans, lambda s: s) == [(0, 2), (3, 17), (17, 19)]
