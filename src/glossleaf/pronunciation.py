"""Select Latin-script readings for Mandarin and Korean text."""

from __future__ import annotations

import gzip
import re
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from types import MappingProxyType
from typing import Final

from glossleaf.korean import romanize_hangul

# CJK Unified Ideographs and compatibility ideographs through Unicode 17.
HAN: Final = (
    "\\u3007\\u3400-\\u4dbf\\u4e00-\\u9fff\\uf900-\\ufaff"
    "\\U00020000-\\U0002a6df\\U0002a700-\\U0002ee5f\\U0002f800-\\U0002fa1f"
    "\\U00030000-\\U0003347f"
)
_HAN_UNIT = f"[{HAN}][\\ufe00-\\ufe0f\\U000e0100-\\U000e01ef]?"
_HAN_RUN = re.compile(f"(?:{_HAN_UNIT})+")
_HAN_CHARACTER = re.compile(_HAN_UNIT)
_HANGUL_WORD = re.compile(
    r"(?:[\uac00-\ud7a3]|[\u1100-\u1112][\u1161-\u1175][\u11a8-\u11c2]?)+"
)


@dataclass(frozen=True)
class PronunciationLanguage:
    label: str
    hint_locale: str


PRONUNCIATION_LANGUAGES: Final = MappingProxyType(
    {
        "zh": PronunciationLanguage("Mandarin Chinese (Pinyin)", "zh-Latn-pinyin"),
        "ko": PronunciationLanguage("Korean (Hangul romanization)", "ko-Latn"),
    }
)
_LANGUAGE_TAGS = {
    "zh": re.compile(r"(?:zh|cmn)(?:-hans|-hant)?(?:-[a-z]{2}|-[0-9]{3})?"),
    "ko": re.compile(r"ko(?:-hang|-kore)?(?:-[a-z]{2}|-[0-9]{3})?"),
}


def _supported_language(tag: str) -> str | None:
    normalized = tag.strip().lower()
    return next(
        (
            key
            for key, pattern in _LANGUAGE_TAGS.items()
            if pattern.fullmatch(normalized)
        ),
        None,
    )


def pronunciation_language(tag: str) -> str:
    language = _supported_language(tag)
    if language is None:
        raise ValueError(
            f"Unsupported pronunciation source language {tag!r}. Use zh or ko."
        )
    return language


def publication_pronunciation_language(
    declared: tuple[str, ...], override: str | None
) -> str:
    if override is not None:
        return pronunciation_language(override)
    languages = {language for tag in declared if (language := _supported_language(tag))}
    if len(languages) != 1:
        raise ValueError(
            "Select a pronunciation source language. The EPUB does not declare "
            "exactly one supported language (Mandarin Chinese or Korean)."
        )
    return languages.pop()


def matches_pronunciation_language(tag: str, language: str) -> bool:
    return _supported_language(tag) == language


@dataclass(frozen=True)
class Reading:
    start: int
    end: int
    text: str


def _read_pinyin(name: str) -> dict[str, str]:
    path = files("glossleaf").joinpath("data", name)
    with path.open("rb") as data, gzip.open(data, "rt", encoding="utf-8") as stream:
        rows = {}
        for line in stream:
            word, reading = line.rstrip("\n").split("\t", 1)
            rows[word] = reading
    return rows


@cache
def _mandarin_data() -> tuple[dict[str, str], dict[str, str], int]:
    characters = _read_pinyin("pinyin-unihan.tsv.gz")
    phrases = _read_pinyin("pinyin-cedict.tsv.gz")
    return characters, phrases, max(map(len, phrases))


def _mandarin(text: str) -> Iterator[tuple[Reading, ...]]:
    characters, phrases, longest_phrase = _mandarin_data()
    for run in _HAN_RUN.finditer(text):
        units = list(_HAN_CHARACTER.finditer(run.group()))
        base = "".join(unit[0][0] for unit in units)
        index = 0
        while index < len(units):
            stop = min(index + longest_phrase, len(units))
            while stop > index + 1:
                phrase = phrases.get(base[index:stop])
                if phrase is not None:
                    spans = units[index:stop]
                    yield tuple(
                        Reading(
                            run.start() + unit.start(),
                            run.start() + unit.end(),
                            syllable,
                        )
                        for unit, syllable in zip(spans, phrase.split(" "), strict=True)
                    )
                    break
                stop -= 1
            else:
                unit = units[index]
                syllable = characters.get(base[index])
                if syllable is not None:
                    yield (
                        Reading(
                            run.start() + unit.start(),
                            run.start() + unit.end(),
                            syllable,
                        ),
                    )
            index = stop


def _korean(text: str) -> Iterator[tuple[Reading, ...]]:
    for word in _HANGUL_WORD.finditer(text):
        yield (Reading(word.start(), word.end(), romanize_hangul(word.group())),)


def pronunciation_readings(text: str, language: str) -> Iterator[tuple[Reading, ...]]:
    """Yield one group per source word and one reading per displayed ruby span."""
    return _READERS[language](text)


_READERS = {"zh": _mandarin, "ko": _korean}
