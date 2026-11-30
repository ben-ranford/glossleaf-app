"""Versioned offline locale catalogue for vocabulary-hint data.

The catalogue identifies a language and script.  It does not guess a related
locale, nor does it turn an unavailable local translation into a cloud request.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Final, Literal

Direction = Literal["ltr", "rtl"]
LOCAL_DATA_VERSION: Final = 1


@dataclass(frozen=True)
class Locale:
    """A target language offered by a Glossleaf profile."""

    tag: str
    autonym: str
    direction: Direction
    offline: bool


class UnknownLocale(ValueError):
    """The profile named a locale that Glossleaf does not recognise."""


class TranslationUnavailable(LookupError):
    """The local catalogue has no reviewed gloss for this sense and locale."""


def _data_path() -> Path:
    return Path(__file__).with_name("data") / "hint-locales-v1.json"


def _idiom_path() -> Path:
    return Path(__file__).with_name("data") / "hint-idioms-v1.json"


def _word_path() -> Path:
    return Path(__file__).with_name("data") / "word-translations-v1.json"


def _published_senses() -> frozenset[str]:
    source = Path(__file__).with_name("data") / "lexicon-v1.json"
    entries = json.loads(source.read_text(encoding="utf-8"))
    return frozenset(
        entry["sense"] for entry in entries if entry["status"] == "published"
    )


@cache
def _catalogue() -> tuple[dict[str, Locale], dict[str, dict[str, str]]]:
    raw = json.loads(_data_path().read_text(encoding="utf-8"))
    if raw.get("version") != LOCAL_DATA_VERSION:
        raise ValueError("unsupported hint locale data version")
    locales: dict[str, Locale] = {}
    translations: dict[str, dict[str, str]] = {}
    for entry in raw["locales"]:
        locale = Locale(
            tag=entry["tag"],
            autonym=entry["autonym"],
            direction=entry["direction"],
            offline=entry["offline"],
        )
        if locale.tag in locales:
            raise ValueError(f"duplicate locale tag: {locale.tag}")
        if locale.direction not in {"ltr", "rtl"}:
            raise ValueError(f"invalid text direction: {locale.direction}")
        if not locale.tag or not locale.autonym:
            raise ValueError("locale tags and autonyms must be non-empty")
        locales[locale.tag] = locale
        translations[locale.tag] = dict(entry["translations"])
    idioms = json.loads(_idiom_path().read_text(encoding="utf-8"))
    if idioms.get("version") != LOCAL_DATA_VERSION:
        raise ValueError("unsupported hint idiom data version")
    if set(idioms["translations"]) != set(locales):
        raise ValueError("idiom translations must cover every hint locale")
    for tag, values in idioms["translations"].items():
        translations[tag].update(values)
    words = json.loads(_word_path().read_text(encoding="utf-8"))
    if words.get("version") != LOCAL_DATA_VERSION:
        raise ValueError("unsupported word translation data version")
    if set(words["translations"]) != set(locales):
        raise ValueError("word translations must cover every hint locale")
    for tag, values in words["translations"].items():
        translations[tag].update(values)
        if not _published_senses().issubset(translations[tag]):
            raise ValueError("word translations must cover every published sense")
    return locales, translations


def locales() -> tuple[Locale, ...]:
    """Return every stable locale choice in catalogue order."""

    return tuple(_catalogue()[0].values())


def locale_for(tag: str) -> Locale:
    """Return the exact canonical locale for *tag*.

    Callers must retain the selected tag.  This prevents a Simplified Chinese
    request from silently using Traditional Chinese, for example.
    """

    try:
        return _catalogue()[0][tag]
    except KeyError as error:
        raise UnknownLocale(f"unknown hint locale: {tag!r}") from error


def lookup_translation(sense: str, tag: str) -> str:
    """Return the reviewed offline gloss for one source sense and target tag."""

    locale_for(tag)
    try:
        value = _catalogue()[1][tag][sense]
    except KeyError as error:
        raise TranslationUnavailable(
            f"no offline translation for {sense!r} in {tag!r}"
        ) from error
    if not value or any(character in value for character in "<>&"):
        raise TranslationUnavailable(
            f"invalid offline translation for {sense!r} in {tag!r}"
        )
    return value
