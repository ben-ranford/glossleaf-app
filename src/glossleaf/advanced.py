"""Resolve an already selected annotation plan through an opted-in provider."""

from __future__ import annotations

import os
import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Iterator, Mapping, MutableMapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from typing import cast

from glossleaf.archive import Book, parse_xhtml
from glossleaf.book_budget import BookBudget, Limits, Price
from glossleaf.contextual import (
    PROMPT_VERSION,
    SCHEMA_VERSION,
    GlossRequest,
    GlossResult,
    SourceTerm,
    resolve_passage,
    valid_gloss,
)
from glossleaf.contextual import HintType as ContextualHintType
from glossleaf.expressions import Expression, discover, prefer_phrases
from glossleaf.foundry import AzureFoundry, FoundryConfig
from glossleaf.lmstudio import LMStudio, LMStudioConfig
from glossleaf.openrouter import OpenRouter, OpenRouterConfig
from glossleaf.provider_messages import messages_dispatch
from glossleaf.render import AnnotationPlan, Candidate, TextSlot, _groups, validate_plan
from glossleaf.responses import ResponsesClient, responses_dispatch
from glossleaf.selection import _WORD, Hint, hint_capacity


@dataclass(frozen=True)
class AdvancedResult:
    """A reusable plan and non-sensitive outcome details for one conversion."""

    plan: AnnotationPlan
    resolved: int
    omitted: int
    requests: int
    provider_accepted: int
    fallbacks: int
    cache_hits: int
    discoveries: int
    omission_reasons: tuple[tuple[str, int], ...] = ()
    retained: int = 0

    @property
    def provider_requests(self) -> int:
        """Count dispatches without retaining their excerpts or diagnostics."""
        return self.requests

    @property
    def accepted_count(self) -> int:
        return self.resolved

    @property
    def skipped_count(self) -> int:
        return self.omitted

    @property
    def omission_reason_counts(self) -> dict[str, int]:
        """Return count-only omission causes suitable for a client report."""
        return dict(self.omission_reasons)


@dataclass(frozen=True)
class _Passage:
    start: int
    end: int
    text: str


def _operator_integer(
    name: str, *, minimum: int = 1, default: int | None = None
) -> int:
    try:
        value = int(os.environ[name])
    except KeyError as exc:
        if default is not None:
            return default
        raise ValueError(f"Configure {name} for Advanced mode.") from exc
    except ValueError as exc:
        raise ValueError(f"Configure {name} as an integer for Advanced mode.") from exc
    if value < minimum:
        raise ValueError(f"Configure {name} as at least {minimum} for Advanced mode.")
    return value


def build_provider_dispatch(
    plan: AnnotationPlan,
) -> tuple[Callable[[dict[str, object]], str], str]:
    """Build one private, budgeted route to retain for a conversion job.

    Call once after consent and reuse its dispatch callable for every retry or
    stored-plan action in that job. Disabled plans do not read environment state.
    """
    advanced = plan.profile.advanced
    if advanced is None or not advanced.enabled:
        raise ValueError("Advanced mode is not enabled for this profile.")
    prefix = f"GLOSSLEAF_{advanced.provider.upper()}"
    provider = advanced.provider
    local = provider in ("lmstudio", "ollama")
    limits = Limits(
        advanced.request_limit,
        _operator_integer(
            f"{prefix}_BOOK_COST_LIMIT_NANODOLLARS",
            default=advanced.cost_limit_nanodollars,
        ),
        advanced.time_limit_seconds,
        _operator_integer(f"{prefix}_OUTPUT_TOKENS", default=512 if local else None),
    )
    if provider == "lmstudio":
        config = LMStudioConfig.from_environment(model=advanced.model)
        budget = BookBudget(limits, Price(0, 0))
        return (
            LMStudio(config).budgeted_dispatch(budget),
            f"{config.base_url}#{config.model}",
        )

    price = (
        Price(0, 0)
        if local
        else Price(
            _operator_integer(f"{prefix}_INPUT_NANOUSD_PER_TOKEN", minimum=0),
            _operator_integer(f"{prefix}_OUTPUT_NANOUSD_PER_TOKEN", minimum=0),
            _operator_integer(f"{prefix}_NANOUSD_PER_REQUEST", minimum=0),
        )
    )
    budget = BookBudget(limits, price)
    if provider in ("anthropic", "ollama"):
        return messages_dispatch(provider, budget)
    if provider == "openrouter":
        openrouter_config = OpenRouterConfig.from_environment(
            model=os.environ.get("GLOSSLEAF_OPENROUTER_MODEL", ""),
            provider=os.environ.get("GLOSSLEAF_OPENROUTER_PROVIDER", ""),
            max_output_tokens=budget.limits.output_tokens,
        )
        return (
            OpenRouter(openrouter_config).budgeted_dispatch(budget),
            openrouter_config.model,
        )
    if provider == "openai":
        model = os.environ.get("GLOSSLEAF_OPENAI_MODEL", "")
        client = ResponsesClient(
            "https://api.openai.com/v1/responses", os.environ.get("OPENAI_API_KEY", "")
        )
        return (
            responses_dispatch(
                model, budget, lambda body, timeout: client.send(body, timeout=timeout)
            ),
            model,
        )
    foundry_config = FoundryConfig.from_environment(
        azure_openai=provider == "azureopenai"
    )
    return (
        AzureFoundry(foundry_config).budgeted_dispatch(budget),
        foundry_config.deployment,
    )


def _source_groups(book: Book) -> Iterator[tuple[str, int, list[TextSlot]]]:
    for chapter in dict.fromkeys(book.chapters):
        root = parse_xhtml(book.entries[chapter].data, entry_name=chapter)
        offset = 0
        for group in _groups(root):
            yield chapter, offset, group
            offset += len(group)


def resolve_advanced(
    book: Book,
    plan: AnnotationPlan,
    *,
    dispatch: Callable[[dict[str, object]], str],
    valid_script: Callable[[str], bool] | None = None,
    model: str,
    cache: MutableMapping[str, str] | None = None,
    prior_hints: Mapping[str, str] | None = None,
    progress: Callable[[int, int, int], None] | None = None,
) -> AdvancedResult:
    """Return a plan with only validated contextual text.

    ``plan_book`` stays local. Calling this function is the explicit Advanced
    boundary. It holds chapter paths and candidate identifiers locally because
    ``resolve_passage`` gives the provider short request-local aliases instead.
    Prior hints must refer to exact spans in this source and the active target
    language. Report completed eligible groups and retained hints after each group.
    """
    advanced = plan.profile.advanced
    if advanced is None or not advanced.enabled:
        raise ValueError("Advanced mode is not enabled for this profile.")
    if not model:
        raise ValueError("Advanced mode requires an operator-configured model.")
    script_check = valid_script or script_validator(plan.profile.effective_language)
    transport_count = getattr(dispatch, "provider_requests", None)
    transport_start = transport_count() if callable(transport_count) else None
    validate_plan(book, plan)
    stored = {} if cache is None else cache
    by_slot: dict[tuple[str, int], list[Candidate]] = defaultdict(list)
    for candidate in plan.candidates:
        by_slot[candidate.chapter, candidate.slot_index].append(candidate)
    prior_hints = prior_hints or {}
    valid_prior = {
        item.id: gloss
        for item in plan.candidates
        if (gloss := prior_hints.get(item.id)) is not None
        and valid_gloss(gloss, script_check)
    }
    reusable = {
        item.id: valid_prior[item.id]
        for item in plan.candidates
        if item.id in valid_prior
        and item.hint.sense is not None
        and not item.hint.sense.startswith(("unlisted:", "colloquial:"))
    }
    total_groups = completed_groups = retained = 0
    if progress is not None:
        total_groups = sum(
            advanced.colloquialisms
            or any(
                (chapter, index) in by_slot
                for index in range(offset, offset + len(group))
            )
            for chapter, offset, group in _source_groups(book)
        )
    candidates: list[Candidate] = []
    requests = 0
    provider_accepted = 0
    fallbacks = 0
    cache_hits = 0
    discoveries = 0
    provider_skipped = 0
    unavailable_or_invalid = 0
    selection_limited = 0
    words_seen = 0
    seen_phrases: set[str] = set()

    for chapter, slot_offset, group in _source_groups(book):
        text = "".join(slot.value for slot in group)
        words_seen += len(_WORD.findall(text))
        capacity = hint_capacity(plan.profile, words_seen)
        remaining = None if capacity is None else max(0, capacity - len(candidates))
        group_end = slot_offset + len(group)
        group_candidates = [
            candidate
            for slot_index in range(slot_offset, group_end)
            for candidate in by_slot.get((chapter, slot_index), ())
        ]
        eligible_group = bool(group_candidates) or advanced.colloquialisms
        if remaining == 0:
            selection_limited += len(group_candidates)
            if progress is not None and eligible_group:
                completed_groups += 1
                progress(completed_groups, total_groups, retained)
            continue
        candidate_span = partial(_absolute_span, slots=group, slot_offset=slot_offset)
        resolved = []
        clipped = []
        spans = [(candidate_span(item), item) for item in group_candidates]
        for passage in _passages(text, advanced.source_token_limit):
            window_candidates = []
            for (start, end), item in spans:
                if not passage.start <= start < passage.end:
                    continue
                if end <= passage.end:
                    window_candidates.append(item)
                elif item.id in reusable:
                    clipped.append(
                        replace(item, hint=replace(item.hint, text=reusable[item.id]))
                    )
                elif (
                    item.hint.language == plan.profile.effective_language
                    and valid_gloss(item.hint.text, script_check)
                ):
                    # The provider cannot resolve a partial phrase.
                    clipped.append(item)
                    fallbacks += 1
            additions, discovery_requests = _expression_candidates(
                passage,
                chapter,
                slot_offset,
                group,
                plan,
                dispatch,
                tuple(
                    boundary - passage.start
                    for boundary in _boundaries(group)
                    if passage.start < boundary < passage.end
                ),
                seen_phrases,
            )
            discoveries += len(additions)
            requests += discovery_requests

            merged = prefer_phrases([*window_candidates, *additions], candidate_span)
            group_result, accepted = _resolve_group(
                passage.text,
                merged,
                group,
                slot_offset,
                plan,
                dispatch,
                script_check,
                stored,
                model,
                valid_prior,
                reusable,
            )
            resolved.extend(accepted)
            requests += group_result.requests
            provider_accepted += group_result.provider_accepted
            fallbacks += group_result.fallbacks
            cache_hits += group_result.cache_hits
            for reason in group_result.skipped.values():
                if reason == "provider skipped":
                    provider_skipped += 1
                else:
                    unavailable_or_invalid += 1
        if clipped:
            resolved = prefer_phrases([*clipped, *resolved], candidate_span)
        resolved.sort(key=lambda item: (item.slot_index, item.hint.start))
        if remaining is not None:
            selection_limited += max(0, len(resolved) - remaining)
        selected = resolved[:remaining]
        candidates.extend(selected)
        retained += sum(item.id in reusable for item in selected)
        if progress is not None and eligible_group:
            completed_groups += 1
            progress(completed_groups, total_groups, retained)
    result = replace(plan, candidates=tuple(candidates))
    omitted = max(0, len(plan.candidates) + discoveries - len(candidates))
    overlapping_or_clipped = max(
        0, omitted - provider_skipped - unavailable_or_invalid - selection_limited
    )
    reasons = tuple(
        (name, count)
        for name, count in (
            ("provider_skipped", provider_skipped),
            ("unavailable_or_invalid", unavailable_or_invalid),
            ("selection_limit", selection_limited),
            ("overlapping_or_clipped", overlapping_or_clipped),
        )
        if count
    )
    if callable(transport_count) and transport_start is not None:
        requests = transport_count() - transport_start
    return AdvancedResult(
        result,
        len(candidates),
        omitted,
        requests,
        provider_accepted,
        fallbacks,
        cache_hits,
        discoveries,
        reasons,
        retained,
    )


def script_validator(language: str) -> Callable[[str], bool]:
    """Return a conservative script check for a target-language hint."""
    scripts = {
        "ar": ("ARABIC",),
        "bn": ("BENGALI",),
        "gu": ("GUJARATI",),
        "hi": ("DEVANAGARI",),
        "ja": ("CJK", "HIRAGANA", "KATAKANA"),
        "ko": ("HANGUL",),
        "mr": ("DEVANAGARI",),
        "pa": ("GURMUKHI",),
        "fa": ("ARABIC",),
        "ru": ("CYRILLIC",),
        "ta": ("TAMIL",),
        "te": ("TELUGU",),
        "th": ("THAI",),
        "uk": ("CYRILLIC",),
        "ur": ("ARABIC",),
        "vi": ("LATIN",),
        "zh-Hans": ("CJK",),
        "zh-Hant": ("CJK",),
    }.get(language, ("LATIN",))

    def check(text: str) -> bool:
        letters = [character for character in text if character.isalpha()]
        return bool(letters) and any(
            any(script in unicodedata.name(character, "") for script in scripts)
            for character in letters
        )

    return check


def advanced_cache_identity(plan: AnnotationPlan, *, model: str) -> tuple[object, ...]:
    """Return safe run identity fields without reading configuration or secrets."""
    advanced = plan.profile.advanced
    if advanced is None or not advanced.enabled:
        raise ValueError("Advanced mode is not enabled for this profile.")
    if not model:
        raise ValueError("Advanced mode requires an operator-configured model.")
    return (
        advanced.provider,
        model,
        plan.data_version,
        PROMPT_VERSION,
        SCHEMA_VERSION,
        plan.profile.hint_type,
        plan.profile.effective_language,
        advanced.colloquialisms,
    )


def _resolve_group(
    text: str,
    candidates: Sequence[Candidate],
    slots: Sequence[TextSlot],
    slot_offset: int,
    plan: AnnotationPlan,
    dispatch: Callable[[dict[str, object]], str],
    valid_script: Callable[[str], bool],
    cache: MutableMapping[str, str],
    model: str,
    valid_prior: Mapping[str, str],
    reusable: Mapping[str, str],
) -> tuple[GlossResult, list[Candidate]]:
    if not candidates:
        return GlossResult({}, {}, 0, 0, 0, 0), []
    terms = [
        SourceTerm(
            item.id,
            _source_text(item, slots, slot_offset),
            item.hint.sense or item.hint.lemma,
            valid_prior.get(item.id, item.hint.text) or None,
            item.hint.language,
        )
        for item in candidates
        if item.id not in reusable
    ]
    # Profile validation keeps pronunciation out of Advanced mode.
    settings = GlossRequest(
        cast(ContextualHintType, plan.profile.hint_type),
        plan.profile.language,
        plan.profile.reading_level or "A1",
        plan.profile.advanced.provider if plan.profile.advanced else "openrouter",
        model,
        plan.profile.advanced.colloquialisms if plan.profile.advanced else False,
    )
    outcome = resolve_passage(
        text,
        terms,
        settings,
        dispatch=dispatch,
        valid_script=valid_script,
        cache=cache,
        source_token_limit=(
            plan.profile.advanced.source_token_limit if plan.profile.advanced else 400
        ),
    )
    resolved = [
        replace(item, hint=replace(item.hint, text=gloss))
        for item in candidates
        if (gloss := outcome.glosses.get(item.id, reusable.get(item.id))) is not None
    ]
    return outcome, resolved


def _expression_candidates(
    passage: _Passage,
    chapter: str,
    slot_offset: int,
    slots: Sequence[TextSlot],
    plan: AnnotationPlan,
    dispatch: Callable[[dict[str, object]], str],
    boundaries: Sequence[int],
    seen_phrases: set[str],
) -> tuple[list[Candidate], int]:
    advanced = plan.profile.advanced
    if advanced is None or not advanced.colloquialisms:
        return [], 0
    requests = 0

    def tracked_dispatch(payload: dict[str, object]) -> str:
        nonlocal requests
        reply = dispatch(payload)
        requests += 1
        return reply

    expressions = discover(
        passage.text,
        enabled=True,
        reading_level=plan.profile.reading_level or "A1",
        known_words=plan.profile.known_words,
        inline_boundaries=boundaries,
        dispatch=tracked_dispatch,
        source_token_limit=advanced.source_token_limit,
    )
    accepted = []
    for expression in expressions:
        key = expression.quote.casefold()
        if key in seen_phrases:
            continue
        seen_phrases.add(key)
        accepted.append(
            _expression_candidate(
                replace(
                    expression,
                    start=expression.start + passage.start,
                    end=expression.end + passage.start,
                ),
                chapter,
                slot_offset,
                slots,
                plan,
            )
        )
    return accepted, requests


def _passages(text: str, source_token_limit: int) -> list[_Passage]:
    """Split a logical group into contiguous excerpts under the hard cap."""
    from glossleaf.contextual import source_tokens

    units: list[tuple[int, int, int, bool]] = []
    for match in re.finditer(r"\w+|[^\w\s]|\s+", text):
        value = match.group()
        cost = source_tokens(value)
        if cost <= source_token_limit:
            units.append(
                (match.start(), match.end(), cost, value.isspace() or value in ".!?")
            )
            continue
        start = match.start()
        while start < match.end():
            end = start + 1
            while (
                end <= match.end()
                and source_tokens(text[start:end]) <= source_token_limit
            ):
                end += 1
            end -= 1
            units.append((start, end, source_tokens(text[start:end]), False))
            start = end

    passages: list[_Passage] = []
    index = 0
    while index < len(units):
        end = index
        used = 0
        preferred: int | None = None
        while end < len(units) and used + units[end][2] <= source_token_limit:
            used += units[end][2]
            end += 1
            if units[end - 1][3]:
                preferred = end
        cut = preferred if preferred is not None and preferred > index else end
        start = units[index][0]
        stop = units[cut - 1][1]
        passages.append(_Passage(start, stop, text[start:stop]))
        index = cut
    return passages


def _expression_candidate(
    expression: Expression,
    chapter: str,
    slot_offset: int,
    slots: Sequence[TextSlot],
    plan: AnnotationPlan,
) -> Candidate:
    start_slot, start = _slot_position(expression.start, slots)
    end = start + len(expression.quote)
    if end > len(slots[start_slot].value):
        raise ValueError("Expression crosses a formatting boundary.")
    return Candidate(
        chapter,
        slot_offset + start_slot,
        Hint(
            start,
            end,
            expression.quote,
            expression.quote.casefold().replace(" ", "_"),
            "",
            plan.profile.effective_language,
            f"colloquial:{expression.quote.casefold()}",
        ),
    )


def _boundaries(slots: Sequence[TextSlot]) -> tuple[int, ...]:
    offset = 0
    result = []
    for slot in slots[:-1]:
        offset += len(slot.value)
        result.append(offset)
    return tuple(result)


def _slot_position(position: int, slots: Sequence[TextSlot]) -> tuple[int, int]:
    offset = 0
    for index, slot in enumerate(slots):
        end = offset + len(slot.value)
        if position < end or (position == end and index == len(slots) - 1):
            return index, position - offset
        offset = end
    raise ValueError("Expression is outside the source group.")


def _source_text(
    candidate: Candidate, slots: Sequence[TextSlot], slot_offset: int
) -> str:
    slot = slots[candidate.slot_index - slot_offset]
    return slot.value[candidate.hint.start : candidate.hint.end]


def _absolute_span(
    candidate: Candidate, slots: Sequence[TextSlot], slot_offset: int
) -> tuple[int, int]:
    before = sum(
        len(slot.value) for slot in slots[: candidate.slot_index - slot_offset]
    )
    return before + candidate.hint.start, before + candidate.hint.end
