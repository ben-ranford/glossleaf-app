"""Match suggested colloquialisms to exact, eligible source text."""

from __future__ import annotations

import json
import re
import unicodedata
from bisect import bisect_right
from collections import Counter
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from typing import TypeVar

from glossleaf.contextual import _unique_fields, source_tokens

LEVELS = ("A1", "A2", "B1", "B2", "C1", "C2")


@dataclass(frozen=True)
class Expression:
    start: int
    end: int
    quote: str
    difficulty: str


def discover(
    excerpt: str,
    *,
    enabled: bool,
    reading_level: str,
    known_words: Collection[str],
    inline_boundaries: Sequence[int],
    dispatch: Callable[[dict[str, object]], str],
    source_token_limit: int = 400,
) -> tuple[Expression, ...]:
    """Ask for exact quotations. Assign positions only after checking the source."""
    if not enabled:
        return ()
    level = LEVELS.index(reading_level)
    if source_token_limit <= 0 or source_tokens(excerpt) > source_token_limit:
        raise ValueError("Passage exceeds the configured source token limit.")
    try:
        raw = dispatch({"excerpt": excerpt, "level": reading_level, "task": "discover"})
        if len(raw) > 64_000:
            return ()
        reply = json.loads(raw, object_pairs_hook=_unique_fields)
    except (OSError, ValueError, RecursionError):
        return ()
    if not isinstance(reply, dict) or set(reply) != {"expressions"}:
        return ()
    proposals = reply["expressions"]
    if not isinstance(proposals, list) or len(proposals) > 32:
        return ()
    counts = Counter(
        item["quote"]
        for item in proposals
        if isinstance(item, dict) and isinstance(item.get("quote"), str)
    )
    known = {word.casefold() for word in known_words}
    expressions: list[Expression] = []
    for proposal in proposals:
        if not isinstance(proposal, dict) or set(proposal) != {
            "quote",
            "usage",
            "confidence",
            "difficulty",
        }:
            continue
        quote, difficulty = proposal["quote"], proposal["difficulty"]
        if (
            not isinstance(quote, str)
            or not 0 < len(quote) <= 100
            or counts[quote] != 1
            or difficulty not in LEVELS
            or LEVELS.index(difficulty) <= level
            or proposal["usage"] != "colloquial"
            or proposal["confidence"] != "high"
            or any(unicodedata.category(c).startswith("C") or c in "<>" for c in quote)
        ):
            continue
        words = re.findall(r"[\w]+(?:['’][\w]+)*", quote.casefold())
        if not words or quote != quote.strip() or quote.casefold() in known:
            continue
        if known.intersection(words):
            continue
        start = excerpt.find(quote)
        end = start + len(quote)
        if start < 0 or excerpt.find(quote, start + 1) != -1:
            continue
        if (start and excerpt[start - 1].isalnum()) or (
            end < len(excerpt) and excerpt[end].isalnum()
        ):
            continue
        boundary = bisect_right(inline_boundaries, start)
        if boundary < len(inline_boundaries) and inline_boundaries[boundary] < end:
            continue
        expressions.append(Expression(start, end, quote, difficulty))
    return tuple(expressions)


T = TypeVar("T")


def prefer_phrases(
    candidates: Sequence[T], span: Callable[[T], tuple[int, int]]
) -> list[T]:
    """Resolve overlapping source spans before applying density and repeat limits."""
    ranked = sorted(
        candidates, key=lambda item: (span(item)[0] - span(item)[1], span(item)[0])
    )
    kept: list[T] = []
    for item in ranked:
        start, end = span(item)
        if all(end <= span(other)[0] or start >= span(other)[1] for other in kept):
            kept.append(item)
    return sorted(kept, key=span)
