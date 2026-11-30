"""Index the graded English vocabulary by the forms readers encounter."""

from __future__ import annotations

import csv
import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Final

LEVELS: Final = ("A1", "A2", "B1", "B2", "C1", "C2")
_DATA = Path(__file__).with_name("data")
_TOKEN = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*")


def _spelling(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).casefold().replace("’", "'")
    return " ".join(normalized.split())


@dataclass(frozen=True)
class Word:
    lemma: str
    pos: str
    level: str
    english: str
    chinese: str
    forms: frozenset[str]


@dataclass
class Vocabulary:
    words: dict[str, list[Word]]
    phrases: dict[str, tuple[re.Pattern[str], ...]]

    def matches(self, text: str) -> Iterator[tuple[re.Match[str], list[Word]]]:
        for token in _TOKEN.finditer(text):
            key = _spelling(token.group())
            for phrase in self.phrases.get(key, ()):
                if match := phrase.match(text, token.start()):
                    yield match, self.words[_spelling(match.group())]
            if key in self.words:
                yield token, self.words[key]


@cache
def vocabulary() -> Vocabulary:
    """Load the immutable package data once for all books in a folder."""
    with (_DATA / "level-glosses.tsv").open(encoding="utf-8", newline="") as stream:
        glosses = {
            (spelling, pos): (english, chinese, inflections)
            for spelling, pos, english, chinese, inflections in csv.reader(
                stream, delimiter="\t"
            )
        }
    context_only = set(
        (_DATA / "context-only.txt").read_text(encoding="utf-8").splitlines()
    )
    words: dict[str, list[Word]] = defaultdict(list)
    for level in LEVELS:
        with (_DATA / "levels" / f"{level}.tsv").open(
            encoding="utf-8", newline=""
        ) as stream:
            for headword, pos in csv.reader(stream, delimiter="\t"):
                variants = [_spelling(part) for part in headword.split("/")]
                for spelling in dict.fromkeys(variants):
                    english, chinese, inflections = glosses.get(
                        (spelling, pos), ("", "", "")
                    )
                    forms = frozenset(variants + inflections.split("|")) - {""}
                    if context_only.intersection(forms):
                        english = chinese = ""
                    word = Word(variants[0], pos, level, english, chinese, forms)
                    for form in {spelling, *filter(None, inflections.split("|"))}:
                        words[form].append(word)
    phrases: dict[str, list[re.Pattern[str]]] = defaultdict(list)
    for form in words:
        first = _TOKEN.match(form)
        if first and first.end() < len(form):
            phrases[first.group()].append(
                re.compile(
                    r"\s+".join(re.escape(part) for part in form.split()).replace(
                        "'", "['’]"
                    )
                    + r"(?![^\W\d_])",
                    re.IGNORECASE,
                )
            )
    return Vocabulary(dict(words), {k: tuple(v) for k, v in phrases.items()})
