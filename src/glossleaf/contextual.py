"""Validate contextual hints before passing them to the EPUB renderer."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import Counter, deque
from collections.abc import Callable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass
from typing import Literal

HintType = Literal["define", "translate"]
PROMPT_VERSION = 2
SCHEMA_VERSION = 1
MAX_HINT_LENGTH = 48


@dataclass(frozen=True)
class GlossRequest:
    """The target language is retained even when definitions are requested."""

    hint_type: HintType
    language: str
    reading_level: str
    provider: str
    model: str
    colloquialisms: bool = False

    @property
    def effective_language(self) -> str:
        return "en" if self.hint_type == "define" else self.language


@dataclass(frozen=True)
class SourceTerm:
    """A locally identified span with an optional gloss in the effective language."""

    identifier: str
    phrase: str
    sense: str
    fallback: str | None = None
    fallback_language: str | None = None


@dataclass(frozen=True)
class GlossResult:
    glosses: dict[str, str]
    skipped: dict[str, str]
    requests: int
    provider_accepted: int
    fallbacks: int
    cache_hits: int


def _unique_fields(fields: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(fields)
    if len(result) != len(fields):
        raise ValueError("Duplicate JSON field.")
    return result


def _read_records(reply: str) -> list[object]:
    if len(reply) > 64_000:
        raise ValueError("Response exceeds the size limit.")
    data = json.loads(reply, object_pairs_hook=_unique_fields)
    if not isinstance(data, dict) or set(data) != {"records"}:
        raise ValueError("Expected a records object.")
    if not isinstance(data["records"], list):
        raise ValueError("Expected a records array.")
    return data["records"]


def _plain_gloss(value: object) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= MAX_HINT_LENGTH
        and value == value.strip()
        and not any(
            char in "<>"
            or (
                unicodedata.category(char) in {"Cc", "Cf", "Cs"}
                and char not in {"\u200c", "\u200d"}
            )
            for char in value
        )
    )


def valid_gloss(text: str, valid_script: Callable[[str], bool]) -> bool:
    """Check display text before accepting a provider or local gloss."""
    return _plain_gloss(text) and valid_script(text)


def _validate(
    reply: str, pending: Mapping[str, SourceTerm], valid_script: Callable[[str], bool]
) -> tuple[dict[str, str | None], dict[str, str]]:
    try:
        records = _read_records(reply)
    except json.JSONDecodeError:
        reason = (
            "incomplete JSON response"
            if reply.lstrip().startswith("{")
            else "invalid JSON response"
        )
        return {}, dict.fromkeys(pending, reason)
    except (ValueError, RecursionError):
        return {}, dict.fromkeys(pending, "invalid JSON response")
    by_id: dict[str, dict[str, object]] = {}
    counts: Counter[str] = Counter()
    for record in records:
        if not isinstance(record, dict) or not isinstance(record.get("id"), str):
            continue
        alias = record["id"]
        if alias in pending:
            counts[alias] += 1
            by_id[alias] = record

    accepted: dict[str, str | None] = {}
    errors: dict[str, str] = {}
    for alias in pending:
        if counts[alias] != 1:
            errors[alias] = "duplicate ID" if counts[alias] else "missing ID"
            continue
        record = by_id[alias]
        if set(record) != {"id", "gloss", "skip"} or type(record["skip"]) is not bool:
            errors[alias] = "invalid record fields"
        elif record["skip"] is True and record["gloss"] is None:
            accepted[alias] = None
        elif (
            record["skip"] is False
            and isinstance(gloss := record["gloss"], str)
            and valid_gloss(gloss, valid_script)
        ):
            accepted[alias] = gloss
        else:
            errors[alias] = (
                "supply a short plain-text hint in the requested language or skip"
            )
    return accepted, errors


def source_tokens(text: str) -> int:
    """Count source words and punctuation, splitting long runs every four UTF-8 bytes.

    This local unit bounds excerpts independently of a provider's billing tokenizer.
    """
    return sum(
        (len(match.group().encode()) + 3) // 4
        for match in re.finditer(r"\w+|[^\w\s]|\s+", text)
    )


def _cache_key(excerpt: str, term: SourceTerm, request: GlossRequest) -> str:
    parts = (
        excerpt,
        term.sense,
        term.phrase,
        request.hint_type,
        request.effective_language,
        request.reading_level,
        request.provider,
        request.model,
        request.colloquialisms,
        PROMPT_VERSION,
        SCHEMA_VERSION,
    )
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def resolve_passage(
    excerpt: str,
    terms: Sequence[SourceTerm],
    settings: GlossRequest,
    *,
    dispatch: Callable[[dict[str, object]], str],
    valid_script: Callable[[str], bool],
    cache: MutableMapping[str, str],
    source_token_limit: int = 400,
) -> GlossResult:
    """Resolve one capped excerpt through a budget-enforcing transport.

    Only aliases and phrases leave the engine. Never put source paths, cache keys,
    fallback text, previous replies or provider diagnostics in a repair request.
    """
    if source_token_limit <= 0 or source_tokens(excerpt) > source_token_limit:
        raise ValueError("Passage exceeds the configured source token limit.")
    if any(not term.phrase or term.phrase not in excerpt for term in terms):
        raise ValueError("Candidate is absent from its passage.")
    if len({term.identifier for term in terms}) != len(terms):
        raise ValueError("Duplicate source candidate.")
    aliases = {f"w{i}": term for i, term in enumerate(terms, start=1)}
    keys = {
        alias: _cache_key(excerpt, term, settings) for alias, term in aliases.items()
    }
    glosses: dict[str, str] = {}
    skipped: dict[str, str] = {}
    pending: dict[str, SourceTerm] = {}
    cache_hits = 0
    for alias, term in aliases.items():
        cached = cache.get(keys[alias])
        if cached is not None and valid_gloss(cached, valid_script):
            glosses[term.identifier] = cached
            cache_hits += 1
        else:
            pending[alias] = term

    requests = 0
    errors: dict[str, str] = {}
    provider_accepted = 0
    # Bound response size per request. Every alias is queued, regardless of
    # passage density. Split a truncated batch before retrying individual IDs.
    ids = tuple(pending)
    batch_size = 8
    batches = deque(
        (ids[i : i + batch_size], 0) for i in range(0, len(ids), batch_size)
    )
    while batches:
        batch_ids, repairs = batches.popleft()
        batch = {alias: pending[alias] for alias in batch_ids}
        payload: dict[str, object] = {
            "excerpt": excerpt,
            "language": settings.effective_language,
            "level": settings.reading_level,
            "hint_type": settings.hint_type,
            "terms": [
                {"id": alias, "phrase": term.phrase} for alias, term in batch.items()
            ],
        }
        if batch_errors := {alias: errors[alias] for alias in batch if alias in errors}:
            payload["errors"] = batch_errors
        try:
            reply = dispatch(payload)
        except OSError:
            errors = dict.fromkeys(pending, "provider unavailable")
            break
        requests += 1
        accepted, failed = _validate(reply, batch, valid_script)
        errors.update(failed)
        for alias, gloss in accepted.items():
            term = pending.pop(alias)
            if gloss is None:
                skipped[term.identifier] = "provider skipped"
            else:
                glosses[term.identifier] = cache[keys[alias]] = gloss
                provider_accepted += 1
        unresolved = tuple(failed)
        if len(unresolved) > 1 and "incomplete JSON response" in failed.values():
            middle = len(unresolved) // 2
            batches.appendleft((unresolved[middle:], 0))
            batches.appendleft((unresolved[:middle], 0))
        elif unresolved and repairs < 2:
            batches.appendleft((unresolved, repairs + 1))

    fallbacks = 0
    for alias, term in pending.items():
        if (
            term.fallback_language == settings.effective_language
            and term.fallback is not None
            and valid_gloss(term.fallback, valid_script)
        ):
            glosses[term.identifier] = term.fallback
            fallbacks += 1
        else:
            skipped[term.identifier] = errors[alias]
    return GlossResult(
        glosses,
        skipped,
        requests,
        provider_accepted,
        fallbacks,
        cache_hits,
    )
