"""Deterministic, offline vocabulary hint selection.

Local hints require a published gloss. With Advanced mode enabled, words outside
the graded list can also be sent for contextual resolution.
"""

from __future__ import annotations

import json
import re
import tomllib
from bisect import bisect_right
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

from glossleaf.locales import TranslationUnavailable, locale_for, lookup_translation
from glossleaf.pronunciation import PRONUNCIATION_LANGUAGES, pronunciation_language
from glossleaf.vocabulary import LEVELS, vocabulary

HintType = Literal["define", "translate", "pronunciation"]
Provider = Literal[
    "openrouter", "foundry", "lmstudio", "openai", "azureopenai", "anthropic", "ollama"
]
PROVIDER_LABELS: Final[dict[Provider, str]] = {
    "openrouter": "OpenRouter",
    "foundry": "Azure Foundry",
    "openai": "OpenAI",
    "azureopenai": "Azure OpenAI",
    "anthropic": "Anthropic",
    "ollama": "Ollama",
    "lmstudio": "LM Studio",
}
Placement = Literal["above", "beside"]
Density = Literal["unlimited", "sparse", "standard", "dense"]
ReadingLevel = Literal["A1", "A2", "B1", "B2", "C1", "C2"]
_WORD = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)?")
_UNLISTED_WORD = re.compile(
    r"(?<![\w-])(?<![A-Za-z]['’])[A-Za-z]+(?:['’][A-Za-z]+)*(?![\w-]|['’][A-Za-z])"
)
_ALLOWED_PROFILE_KEYS: Final = {
    "schema_version",
    "language",
    "placement",
    "density",
    "max_hints",
    "known_words",
    "reading_level",
    "hint_type",
    "source_language",
    "advanced",
}
_PROFILE_SCHEMA_VERSION: Final = 3
_LEGACY_PROFILE_SCHEMA_VERSION: Final = 1
DATA_VERSION: Final = 3
_READING_LEVELS: Final = LEVELS
_DENSITY_WORDS_PER_HINT: Final = {"sparse": 150, "standard": 80, "dense": 35}
_COMMON_WORD_FREQUENCY: Final = 4.8
_REPEAT_DISTANCE_WORDS: Final = 120
_MAX_HINT_LENGTH: Final = 32


@dataclass(frozen=True)
class Profile:
    """Reader preferences used for one deterministic selection run."""

    schema_version: int = _LEGACY_PROFILE_SCHEMA_VERSION
    language: str = "en"
    placement: Placement = "above"
    density: Density = "unlimited"
    known_words: frozenset[str] = frozenset()
    reading_level: ReadingLevel | None = None
    hint_type: HintType = "define"
    advanced: AdvancedSettings | None = None
    max_hints: int | None = None
    source_language: str | None = None

    @property
    def effective_language(self) -> str:
        if self.hint_type == "pronunciation" and self.source_language is not None:
            return PRONUNCIATION_LANGUAGES[self.source_language].hint_locale
        return self.language if self.hint_type == "translate" else "en"

    def __post_init__(self) -> None:
        if (
            not isinstance(self.schema_version, int)
            or isinstance(self.schema_version, bool)
            or self.schema_version
            not in {_LEGACY_PROFILE_SCHEMA_VERSION, 2, _PROFILE_SCHEMA_VERSION}
        ):
            raise ValueError(f"unsupported schema_version: {self.schema_version!r}")
        if self.schema_version == 1 and self.language != "en":
            raise ValueError("language must be 'en'")
        if not isinstance(self.language, str):
            raise ValueError("language must be a canonical language tag")
        if self.schema_version in {2, 3}:
            locale_for(self.language)
        if self.hint_type not in ("define", "translate", "pronunciation"):
            raise ValueError(
                "hint_type must be 'define', 'translate', or 'pronunciation'"
            )
        if self.schema_version == 1 and self.hint_type == "translate":
            raise ValueError("translation requires schema_version = 2")
        if self.hint_type == "pronunciation":
            if self.schema_version == 1:
                raise ValueError("pronunciation requires schema_version = 2")
            if self.reading_level is not None or self.language != "en":
                raise ValueError(
                    "Pronunciation uses the source language without an English level "
                    "or translation target."
                )
            if self.advanced is not None:
                raise ValueError("Pronunciation is offline. Remove Advanced settings.")
            if self.source_language is not None:
                if not isinstance(self.source_language, str):
                    raise ValueError("source_language must be a language tag")
                object.__setattr__(
                    self,
                    "source_language",
                    pronunciation_language(self.source_language),
                )
        elif self.source_language is not None:
            raise ValueError("source_language requires pronunciation mode")
        if not isinstance(self.placement, str) or self.placement not in {
            "above",
            "beside",
        }:
            raise ValueError("placement must be 'above' or 'beside'")
        if not isinstance(self.density, str) or (
            self.density != "unlimited" and self.density not in _DENSITY_WORDS_PER_HINT
        ):
            raise ValueError(
                "density must be 'unlimited', 'sparse', 'standard', or 'dense'"
            )
        if self.max_hints is not None and (
            type(self.max_hints) is not int or self.max_hints <= 0
        ):
            raise ValueError("max_hints must be a positive integer")
        if not isinstance(self.known_words, frozenset) or not all(
            isinstance(word, str) for word in self.known_words
        ):
            raise ValueError("known_words must be a frozenset of strings")
        if self.schema_version == _LEGACY_PROFILE_SCHEMA_VERSION:
            if self.reading_level is not None:
                raise ValueError("reading_level requires schema_version = 2")
        elif (
            self.hint_type != "pronunciation"
            and self.reading_level not in _READING_LEVELS
        ):
            raise ValueError("reading_level must be A1, A2, B1, B2, C1, or C2")
        if self.schema_version < 3 and self.advanced is not None:
            raise ValueError("advanced settings require schema_version = 3")
        object.__setattr__(
            self, "known_words", frozenset(word.lower() for word in self.known_words)
        )


def hint_capacity(profile: Profile, words_seen: int) -> int | None:
    """Return the reader's cumulative allowance after words_seen source words."""
    spacing = _DENSITY_WORDS_PER_HINT.get(profile.density)
    if spacing is None:
        return profile.max_hints
    density_limit = max(1, (words_seen + spacing - 1) // spacing)
    return (
        density_limit
        if profile.max_hints is None
        else min(profile.max_hints, density_limit)
    )


@dataclass(frozen=True)
class AdvancedSettings:
    """Opt-in provider choices stored without any credentials or prices."""

    enabled: bool = False
    provider: Provider = "openrouter"
    colloquialisms: bool = False
    source_token_limit: int = 400
    request_limit: int | None = None
    time_limit_seconds: int | None = None
    cost_limit_nanodollars: int = 1_000_000

    model: str | None = None

    def __post_init__(self) -> None:
        if type(self.enabled) is not bool or type(self.colloquialisms) is not bool:
            raise ValueError("advanced enabled and colloquialisms must be booleans")
        if not isinstance(self.provider, str) or self.provider not in PROVIDER_LABELS:
            raise ValueError(
                f"advanced provider must be one of {', '.join(PROVIDER_LABELS)}"
            )
        if self.model is not None and (
            self.provider != "lmstudio"
            or not isinstance(self.model, str)
            or not self.model
            or not self.model.isprintable()
            or self.model != self.model.strip()
        ):
            raise ValueError("model must be a printable LM Studio model ID.")
        optional_limits = (self.request_limit, self.time_limit_seconds)
        limits = (self.source_token_limit, self.cost_limit_nanodollars)
        numeric = (*limits, *(value for value in optional_limits if value is not None))
        if not all(type(value) is int for value in numeric):
            raise ValueError("advanced limits must be integers")
        if not 1 <= self.source_token_limit <= 400:
            raise ValueError("advanced source_token_limit must be from 1 through 400")
        if min(numeric) <= 0:
            raise ValueError("advanced limits must be positive")


@dataclass(frozen=True)
class Hint:
    """One source span and its reviewed display text."""

    start: int
    end: int
    word: str
    lemma: str
    text: str
    language: str
    sense: str | None = None


@dataclass(frozen=True)
class _LexiconEntry:
    lemma: str
    forms: frozenset[str]
    context_any: frozenset[str]
    english_hint: str
    status: str
    sentence_initial_safe: bool
    sense: str = ""
    difficulty: ReadingLevel | None = None
    rating: Literal["estimated"] | None = None
    advanced_only: bool = False
    catalogue: bool = False
    chinese: str = ""


def load_profile(path: Path) -> Profile:
    """Load a strict, intentionally small TOML reader profile."""

    with path.open("rb") as profile_file:
        return profile_from_settings(tomllib.load(profile_file))


def profile_from_settings(data: Mapping[str, Any]) -> Profile:
    """Validate reader settings received from a TOML file or the web interface."""
    unknown_keys = set(data) - _ALLOWED_PROFILE_KEYS
    if unknown_keys:
        raise ValueError(f"unknown profile keys: {', '.join(sorted(unknown_keys))}")

    schema_version = data.get("schema_version", _LEGACY_PROFILE_SCHEMA_VERSION)
    language = data.get("language", "en")
    placement = data.get("placement", "above")
    density = data.get("density", "unlimited")
    known_words = data.get("known_words", [])
    reading_level = data.get("reading_level")
    if not isinstance(known_words, list) or not all(
        isinstance(word, str) for word in known_words
    ):
        raise ValueError("known_words must be an array of strings")
    raw_advanced = data.get("advanced")
    if raw_advanced is not None and not isinstance(raw_advanced, Mapping):
        raise ValueError("advanced must be an object")
    if raw_advanced is not None:
        allowed_advanced = {
            "enabled",
            "provider",
            "model",
            "colloquialisms",
            "source_token_limit",
            "request_limit",
            "time_limit_seconds",
            "cost_limit_nanodollars",
        }
        unknown_advanced = set(raw_advanced) - allowed_advanced
        if unknown_advanced:
            names = ", ".join(sorted(str(key) for key in unknown_advanced))
            raise ValueError(f"unknown advanced settings: {names}")
    advanced = (
        None
        if raw_advanced is None
        else AdvancedSettings(
            enabled=raw_advanced.get("enabled", False),
            provider=raw_advanced.get("provider", "openrouter"),
            model=raw_advanced.get("model"),
            colloquialisms=raw_advanced.get("colloquialisms", False),
            source_token_limit=raw_advanced.get("source_token_limit", 400),
            request_limit=raw_advanced.get("request_limit"),
            time_limit_seconds=raw_advanced.get("time_limit_seconds"),
            cost_limit_nanodollars=raw_advanced.get(
                "cost_limit_nanodollars", 1_000_000
            ),
        )
    )
    return Profile(
        schema_version=schema_version,
        language=language,
        placement=placement,
        density=density,
        known_words=frozenset(word.lower() for word in known_words),
        reading_level=reading_level,
        hint_type=data.get("hint_type", "define"),
        advanced=advanced,
        max_hints=data.get("max_hints"),
        source_language=data.get("source_language"),
    )


def _default_frequency(word: str) -> float:
    """Return wordfreq's Zipf frequency without exporting its bundled data."""

    try:
        from wordfreq import zipf_frequency
    except ImportError as error:  # pragma: no cover - installation contract
        raise RuntimeError("wordfreq is required to select vocabulary hints") from error
    return float(zipf_frequency(word, "en"))


def _load_lexicon() -> tuple[_LexiconEntry, ...]:
    data_directory = Path(__file__).with_name("data")
    path = data_directory / "lexicon-v1.json"
    raw_entries = json.loads(path.read_text(encoding="utf-8"))
    difficulty = {
        (entry["lemma"], entry["sense"]): entry
        for entry in json.loads(
            (data_directory / "difficulty-v1.json").read_text(encoding="utf-8")
        )
    }
    raw_entries.extend(
        json.loads((data_directory / "phrases-v1.json").read_text(encoding="utf-8"))
    )
    return tuple(
        _LexiconEntry(
            lemma=entry["lemma"],
            forms=frozenset(entry["forms"]),
            context_any=frozenset(entry["context_any"]),
            english_hint=entry["english_hint"],
            status=entry["status"],
            sentence_initial_safe=entry.get("sentence_initial_safe", False),
            sense=entry["sense"],
            difficulty=difficulty.get((entry["lemma"], entry["sense"]), {}).get(
                "difficulty"
            ),
            rating=difficulty.get((entry["lemma"], entry["sense"]), {}).get("rating"),
            advanced_only=entry.get("advanced_only", False),
        )
        for entry in raw_entries
    )


class Selector:
    """Choose published hints while retaining repeat suppression across calls."""

    def __init__(
        self,
        profile: Profile,
        *,
        frequency: Callable[[str], float] = _default_frequency,
        lexicon: tuple[_LexiconEntry, ...] | None = None,
    ) -> None:
        self.profile = profile
        self._frequency = frequency
        self._advanced = profile.advanced is not None and profile.advanced.enabled
        self._lexicon = lexicon if lexicon is not None else _load_lexicon()
        self._graded = (
            vocabulary() if lexicon is None and profile.reading_level else None
        )
        self._curated = {form for entry in self._lexicon for form in entry.forms}
        self._words_seen = 0
        self._hints_emitted = 0
        self._last_selected_at: dict[str, int] = {}

    def choose(self, text: str, *, inline_boundaries: Sequence[int] = ()) -> list[Hint]:
        """Return source-ordered hints for eligible words in *text*.

        Inline boundaries are sorted character offsets between XHTML text nodes.
        Words that cross a boundary still supply context for nearby words.
        """

        matches = list(_WORD.finditer(text))
        words_seen = self._words_seen + len(matches)
        # Provider candidates are provisional. Apply reader limits after resolution.
        capacity = None if self._advanced else hint_capacity(self.profile, words_seen)
        remaining = None if capacity is None else max(0, capacity - self._hints_emitted)
        if remaining == 0:
            self._words_seen = words_seen
            return []
        select = (
            self._choose_v1
            if self.profile.schema_version == _LEGACY_PROFILE_SCHEMA_VERSION
            else self._choose_v2
        )
        hints = select(text, matches, inline_boundaries, remaining)
        self._words_seen = words_seen
        self._hints_emitted += len(hints)
        return hints

    def _choose_v1(
        self,
        text: str,
        matches: list[re.Match[str]],
        inline_boundaries: Sequence[int],
        remaining: int | None,
    ) -> list[Hint]:
        hints: list[Hint] = []
        for index, match in enumerate(matches):
            hint = self._candidate(match, text, self._words_seen + index)
            if hint is None or not self._is_placeable(hint, inline_boundaries):
                continue
            hints.append(hint)
            self._last_selected_at[hint.lemma] = self._words_seen + index
            if len(hints) == remaining:
                break
        return hints

    def _choose_v2(
        self,
        text: str,
        matches: list[re.Match[str]],
        inline_boundaries: Sequence[int],
        remaining: int | None,
    ) -> list[Hint]:
        positions = [match.start() for match in matches]
        hints: list[Hint] = []
        for match, entry in self._difficulty_candidates(text):
            if hints and match.start() < hints[-1].end:
                continue
            word_position = bisect_right(positions, match.start() - 1)
            hint = self._candidate(match, text, self._words_seen + word_position, entry)
            if hint is None or not self._is_placeable(hint, inline_boundaries):
                continue
            hints.append(hint)
            self._last_selected_at[hint.lemma] = self._words_seen + word_position
            if len(hints) == remaining:
                break
        return hints

    def _difficulty_candidates(
        self, text: str
    ) -> list[tuple[re.Match[str], _LexiconEntry]]:
        candidates: list[tuple[re.Match[str], _LexiconEntry]] = []
        for entry in self._lexicon:
            if entry.status != "published" or not self._eligible_difficulty(entry):
                continue
            for form in entry.forms:
                pattern = re.compile(
                    rf"(?<![A-Za-z]){re.escape(form)}(?![A-Za-z])", re.I
                )
                candidates.extend((match, entry) for match in pattern.finditer(text))
        if self._graded is not None and self.profile.reading_level is not None:
            reader_level = LEVELS.index(self.profile.reading_level)
            for match, senses in self._graded.matches(text):
                form = match.group().casefold()
                if form in self._curated:
                    continue
                # A familiar spelling may have several parts of speech. Use its
                # earliest attested level unless a curated sense supplies context.
                level = senses[0].level
                if LEVELS.index(level) <= reader_level:
                    continue
                for sense in senses:
                    if sense.level != level:
                        break
                    candidates.append(
                        (
                            match,
                            _LexiconEntry(
                                lemma=sense.lemma,
                                forms=sense.forms,
                                context_any=frozenset(),
                                english_hint=sense.english,
                                status="published",
                                sentence_initial_safe=True,
                                sense=f"profile:{sense.lemma}:{sense.pos}",
                                catalogue=True,
                                chinese=sense.chinese,
                            ),
                        )
                    )
            if self._advanced:
                for match in _UNLISTED_WORD.finditer(text):
                    word = match.group()
                    form = word.lower().replace("’", "'")
                    # The model can resolve title case at the start of a sentence.
                    # Inside a sentence it usually denotes a name or product.
                    initial_title = word.istitle() and _is_sentence_initial(match, text)
                    if not word.islower() and not initial_title:
                        continue
                    if form in self._graded.words or form in self._curated:
                        continue
                    candidates.append(
                        (
                            match,
                            _LexiconEntry(
                                lemma=form,
                                forms=frozenset({form}),
                                context_any=frozenset(),
                                english_hint="",
                                status="published",
                                sentence_initial_safe=initial_title,
                                sense=f"unlisted:{form}",
                                catalogue=True,
                            ),
                        )
                    )
        return sorted(
            candidates,
            key=lambda item: (item[0].start(), -(item[0].end() - item[0].start())),
        )

    def _eligible_difficulty(self, entry: _LexiconEntry) -> bool:
        if entry.difficulty is None or self.profile.reading_level is None:
            return False
        return _READING_LEVELS.index(entry.difficulty) > _READING_LEVELS.index(
            self.profile.reading_level
        )

    @staticmethod
    def _is_placeable(hint: Hint, inline_boundaries: Sequence[int]) -> bool:
        next_boundary = bisect_right(inline_boundaries, hint.start)
        return not (
            next_boundary < len(inline_boundaries)
            and inline_boundaries[next_boundary] < hint.end
        )

    def _candidate(
        self,
        match: re.Match[str],
        text: str,
        word_position: int,
        entry: _LexiconEntry | None = None,
    ) -> Hint | None:
        word = match.group()
        normalized = word.lower()
        if normalized in self.profile.known_words:
            return None
        if self._advanced:
            before = text[max(0, match.start() - 1) : match.start()]
            after = text[match.end() : match.end() + 1]
            if any(char.isalnum() or char == "_" for char in before + after):
                return None
        if entry is None:
            entry = next(
                (
                    candidate
                    for candidate in self._lexicon
                    if normalized in candidate.forms
                    and candidate.status == "published"
                    and not candidate.advanced_only
                ),
                None,
            )
        if entry is None or self._known(entry, normalized):
            return None
        if word[0].isupper() and not (
            _is_sentence_initial(match, text) and entry.sentence_initial_safe
        ):
            return None
        last_position = self._last_selected_at.get(entry.lemma)
        if (
            last_position is not None
            and word_position - last_position < _REPEAT_DISTANCE_WORDS
        ):
            return None
        if (
            not self._advanced
            and " " not in normalized
            and (
                self._frequency(normalized) > _COMMON_WORD_FREQUENCY
                or (
                    entry.catalogue
                    and entry.lemma != normalized
                    and self._frequency(entry.lemma) > _COMMON_WORD_FREQUENCY
                )
            )
        ):
            return None
        if not entry.catalogue and not self._context_matches(entry, text, match):
            return None
        hint_text = entry.english_hint
        if self.profile.hint_type == "translate":
            if entry.catalogue:
                hint_text = {"zh-Hans": entry.chinese, "en": entry.english_hint}.get(
                    self.profile.language, ""
                )
            else:
                try:
                    hint_text = lookup_translation(entry.sense, self.profile.language)
                except TranslationUnavailable:
                    return None
        if len(hint_text) > _MAX_HINT_LENGTH:
            return None
        if not hint_text and not self._advanced:
            return None
        return Hint(
            start=match.start(),
            end=match.end(),
            word=word,
            lemma=entry.lemma,
            text=hint_text,
            language=self.profile.effective_language,
            sense=entry.sense,
        )

    @staticmethod
    def _context_matches(entry: _LexiconEntry, text: str, match: re.Match[str]) -> bool:
        sentence_start = (
            max(
                text.rfind(".", 0, match.start()),
                text.rfind("!", 0, match.start()),
                text.rfind("?", 0, match.start()),
            )
            + 1
        )
        sentence_end = min(
            position
            for position in (
                text.find(".", match.end()),
                text.find("!", match.end()),
                text.find("?", match.end()),
                len(text),
            )
            if position >= 0
        )
        context_words = {
            context_match.group().lower()
            for context_match in _WORD.finditer(text[sentence_start:sentence_end])
        }
        return bool(entry.context_any.intersection(context_words))

    def _known(self, entry: _LexiconEntry, normalized: str) -> bool:
        known = self.profile.known_words
        return (
            normalized in known
            or entry.lemma in known
            or entry.lemma.replace("_", " ") in known
            or any(form in known for form in entry.forms)
        )


def _is_sentence_initial(match: re.Match[str], text: str) -> bool:
    """Return whether *match* starts text or follows terminal punctuation."""

    preceding = text[: match.start()].rstrip().rstrip("\"'‘“([")
    preceding = preceding.rstrip()
    return not preceding or preceding[-1] in ".!?"
