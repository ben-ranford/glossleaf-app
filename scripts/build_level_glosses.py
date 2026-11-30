"""Build the compact bilingual gloss catalogue from the pinned lexical sources.

The input profiles hold the spelling and part of speech. ECDICT supplies short
dictionary wording and attested inflections. This script deliberately leaves a
field blank when it cannot select a complete, natural gloss within the display
limit; it never truncates a definition.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import unicodedata
import zipfile
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

MAX_GLOSS_LENGTH = 32
PROJECT_ROOT = Path(__file__).parents[1]
DEFAULT_OUTPUT = PROJECT_ROOT / "src/glossleaf/data/level-glosses.tsv"
DEFAULT_CONTEXT_OUTPUT = PROJECT_ROOT / "src/glossleaf/data/context-only.txt"
_POS_PREFIX = re.compile(
    r"^(?:(?:a|ad|adj|adjective|adv|art|aux|conj|det|int|interj|n|num|"
    r"prep|pron|r|s|v|verb|vi|vt)\.\s*)+|^(?:a|r|s)\s+",
    flags=re.IGNORECASE,
)
_PARENS = re.compile(r"[（(][^()（）]*[)）]")
_SPACE = re.compile(r"\s+")
_CJK = re.compile(r"[\u3400-\u9fff]")
_SENSE_SPLIT = re.compile(r"(?:\\n|\n|[;；])")
_MARKUP = re.compile(r"[<>{}\[\]]|\.{3}|…")
_UNHELPFUL_ENGLISH = re.compile(
    r"^(?:and|or|but|that|which|who|whose|when|where|while|because|if|"
    r"of|to|for|with|without|as|in|at|on|by)\b",
    flags=re.IGNORECASE,
)
_MARKED_SENSE = re.compile(r"^\s*(?:\[[^\]]+\]|【[^】]+】)")
_POS_LABELS = {
    "adjective": frozenset({"a", "adj", "adjective", "s"}),
    "adverb": frozenset({"ad", "adv", "adverb", "r"}),
    "be-verb": frozenset({"v", "vi", "vt", "verb"}),
    "conjunction": frozenset({"conj", "conjunction"}),
    "determiner": frozenset({"art", "article", "det", "determiner"}),
    "do-verb": frozenset({"v", "vi", "vt", "verb"}),
    "have-verb": frozenset({"v", "vi", "vt", "verb"}),
    "infinitive-to": frozenset({"prep", "preposition"}),
    "interjection": frozenset({"int", "interj", "interjection"}),
    "modal auxiliary": frozenset({"aux", "v", "verb"}),
    "noun": frozenset({"n", "noun"}),
    "number": frozenset({"num", "number"}),
    "preposition": frozenset({"prep", "preposition"}),
    "pronoun": frozenset({"pron", "pronoun"}),
    "verb": frozenset({"v", "vi", "vt", "verb"}),
}
_INFLECTION_CODES = {
    "noun": frozenset({"s"}),
    "verb": frozenset({"3", "d", "i", "p"}),
    "be-verb": frozenset({"3", "d", "i", "p"}),
    "do-verb": frozenset({"3", "d", "i", "p"}),
    "have-verb": frozenset({"3", "d", "i", "p"}),
    "adjective": frozenset({"r", "t"}),
    "adverb": frozenset({"r", "t"}),
}
_WORDNET_FILES = {
    "noun": "noun",
    "verb": "verb",
    "adjective": "adj",
    "adverb": "adv",
}


@dataclass(frozen=True)
class ProfileEntry:
    """One spelling/POS entry from a CEFR profile."""

    spelling: str
    part_of_speech: str


@dataclass(frozen=True)
class DictionaryEntry:
    """The ECDICT fields used to create a display record."""

    word: str
    definition: str
    translation: str
    exchange: str


@dataclass(frozen=True)
class GlossEntry:
    """One row in the checked-in bilingual catalogue."""

    spelling: str
    part_of_speech: str
    english: str
    chinese: str
    inflections: tuple[str, ...]

    def tsv(self) -> str:
        fields = (
            self.spelling,
            self.part_of_speech,
            self.english,
            self.chinese,
            "|".join(self.inflections),
        )
        return "\t".join(_quote_tsv(field) for field in fields)


@dataclass(frozen=True)
class WordNetSenses:
    """The ambiguity facts needed before a spelling can use a local gloss."""

    counts: tuple[int, ...]
    domain_restricted: bool = False

    @property
    def requires_context(self) -> bool:
        return sum(self.counts) > 1 or self.domain_restricted


@dataclass(frozen=True)
class Metrics:
    """Coverage figures emitted on every generation or check run."""

    profile_entries: int
    duplicate_profile_entries: int
    written_entries: int
    english_present: int
    chinese_present: int
    both_present: int
    english_missing: int
    chinese_missing: int
    unmatched_dictionary_entries: int
    missing_profile_part_of_speech: int
    wordnet_english_fallback: int


def _key(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold().strip()


def _clean(value: str) -> str:
    return _SPACE.sub(" ", value).strip(" .,:;；")


def _quote_tsv(value: str) -> str:
    if not value:
        return '""'
    return f'"{value.replace(chr(34), chr(34) * 2)}"' if "\t" in value else value


def _displayable(value: str, spelling: str) -> bool:
    if not value or len(value) > MAX_GLOSS_LENGTH:
        return False
    if "\t" in value or "\n" in value or "\r" in value:
        return False
    return not _MARKUP.search(value) and _key(value) != _key(spelling)


def _matches_pos(sense: str, part_of_speech: str) -> tuple[bool, str]:
    prefix = _POS_PREFIX.match(sense)
    if prefix is None:
        return False, ""
    candidate = sense[prefix.end() :]
    if _MARKED_SENSE.match(candidate):
        return False, ""
    if not part_of_speech:
        return True, candidate
    labels = _POS_LABELS.get(part_of_speech)
    if labels is None:
        return False, ""
    label_text = prefix.group(0).casefold()
    found = set(re.findall(r"[a-z]+", label_text))
    return bool(found & labels), candidate


def _english_gloss(entry: DictionaryEntry, spelling: str, part_of_speech: str) -> str:
    """Select a complete short English sense; never slice a long definition."""
    for sense in _SENSE_SPLIT.split(entry.definition):
        matches, candidate = _matches_pos(sense, part_of_speech)
        candidate = _clean(candidate)
        if (
            matches
            and _displayable(candidate, spelling)
            and not _UNHELPFUL_ENGLISH.match(candidate)
        ):
            return candidate
    return ""


def _chinese_gloss(
    entry: DictionaryEntry,
    spelling: str,
    part_of_speech: str,
    aligned: Sequence[str] = (),
) -> str:
    """Choose a Chinese lemma from the same ranked WordNet sense as the headword."""
    if not aligned:
        return ""
    dictionary: list[str] = []
    for sense in _SENSE_SPLIT.split(entry.translation):
        matches, candidate = _matches_pos(sense, part_of_speech)
        if matches:
            dictionary.extend(
                _clean(part)
                for part in re.split(r"[，,、]", _PARENS.sub("", candidate))
            )
    options = [
        term for term in aligned if _CJK.search(term) and _displayable(term, spelling)
    ]
    for term in dictionary:
        if term in options:
            return term

    # COW often gives several equivalents for the same meaning. Prefer a word
    # corroborated by ECDICT, including near-synonyms with a common character.
    def agreement(term: str) -> float:
        return max(
            (len(set(term) & set(d)) / len(set(term) | set(d)) for d in dictionary),
            default=0.0,
        )

    if len(options) == 1:
        return options[0]
    if options:
        best = max(options, key=agreement)
        if agreement(best):
            return best
    return ""


def chinese_synsets(path: Path) -> dict[str, list[str]]:
    """Read aligned Simplified Chinese lemmas, omitting morphology templates."""
    terms: dict[str, list[str]] = defaultdict(list)
    with zipfile.ZipFile(path) as archive:
        with archive.open("omw-1.4/cow/wn-data-cmn.tab") as stream:
            for line in stream:
                fields = line.decode("utf-8").rstrip().split("\t")
                if len(fields) == 3 and fields[1] == "cmn:lemma":
                    value = fields[2]
                    if value.isalpha() and _CJK.search(value):
                        terms[fields[0]].append(value)
    return terms


def _wordnet_gloss(synonyms: Sequence[str], spelling: str) -> str:
    for synonym in synonyms:
        candidate = _clean(synonym.replace("_", " "))
        if _displayable(candidate, spelling) and not _UNHELPFUL_ENGLISH.match(
            candidate
        ):
            return candidate
    return ""


def _inflections(exchange: str, part_of_speech: str) -> tuple[str, ...]:
    accepted_codes = _INFLECTION_CODES.get(part_of_speech, frozenset())
    forms: list[str] = []
    for field in exchange.split("/"):
        code, separator, value = field.partition(":")
        if not separator or code not in accepted_codes:
            continue
        form = _key(value)
        if form and form not in forms:
            forms.append(form)
    return tuple(forms)


def load_wordnet(
    path: Path, aligned: dict[str, list[str]]
) -> tuple[dict[tuple[str, str], tuple[str, ...]], dict[tuple[str, str], list[str]]]:
    """Load each WordNet word's first frequency-ordered synonym set."""
    synonyms: dict[tuple[str, str], tuple[str, ...]] = {}
    chinese: dict[tuple[str, str], list[str]] = {}
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        license_name = next(name for name in names if name.endswith("LICENSE"))
        root = license_name.rsplit("/", 1)[0]
        for profile_pos, wordnet_pos in _WORDNET_FILES.items():
            index_name = f"{root}/index.{wordnet_pos}"
            data_name = f"{root}/data.{wordnet_pos}"
            data = archive.read(data_name)
            for line in archive.read(index_name).decode("ascii").splitlines():
                if line.startswith(" "):
                    continue
                fields = line.split()
                if len(fields) < 7:
                    continue
                pointer_count = int(fields[3])
                offset_index = 6 + pointer_count
                if len(fields) <= offset_index:
                    continue
                offset = int(fields[offset_index])
                end = data.index(b" |", offset)
                synset = data[offset:end].decode("ascii").split()
                word_count = int(synset[3], 16)
                words = tuple(
                    synset[4 + position * 2].replace("_", " ")
                    for position in range(word_count)
                )
                key = (_key(fields[0].replace("_", " ")), profile_pos)
                stop = data.index(b"\n", end)
                definition = (
                    data[end + 3 : stop].decode("ascii").split('; "', 1)[0].strip()
                )
                synonyms[key] = (definition, *words)
                synset_id = f"{fields[offset_index]}-{fields[1]}"
                chinese[key] = aligned.get(synset_id, [])
    return synonyms, chinese


def wordnet_senses(path: Path) -> dict[str, WordNetSenses]:
    """Return ambiguity facts for each WordNet spelling.

    The graded selector chooses by spelling before it can establish a WordNet
    sense. Any spelling with more than one attested sense, including one sense
    in each of two parts of speech, must therefore be resolved contextually. A
    single sense marked by WordNet as topic, region or usage restricted also
    needs context because the reader's surrounding text may not fit that domain.
    """
    counts: dict[str, list[int]] = defaultdict(list)
    restricted: dict[str, bool] = defaultdict(bool)
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        for wordnet_pos in _WORDNET_FILES.values():
            index_name = next(
                name for name in names if name.endswith(f"index.{wordnet_pos}")
            )
            for line in archive.read(index_name).decode("ascii").splitlines():
                if line.startswith(" "):
                    continue
                fields = line.split()
                if len(fields) < 6:
                    continue
                pointer_count = int(fields[3])
                sense_count_index = 4 + pointer_count
                if len(fields) <= sense_count_index:
                    continue
                spelling = _key(fields[0].replace("_", " "))
                counts[spelling].append(int(fields[sense_count_index]))
                restricted[spelling] = restricted[spelling] or any(
                    pointer.startswith(";") for pointer in fields[4:sense_count_index]
                )
    return {
        spelling: WordNetSenses(tuple(values), restricted[spelling])
        for spelling, values in counts.items()
    }


def context_only_spellings(
    profiles: Iterable[ProfileEntry], senses: dict[str, WordNetSenses]
) -> tuple[str, ...]:
    """Return profile spellings whose WordNet sense cannot be known locally."""
    spellings = {_key(profile.spelling) for profile in profiles}
    return tuple(
        sorted(
            word
            for word in spellings
            if senses.get(word, WordNetSenses(())).requires_context
        )
    )


def render_context_only(spellings: Iterable[str]) -> str:
    return "\n".join(spellings) + "\n"


def load_profiles(paths: Iterable[Path]) -> tuple[ProfileEntry, ...]:
    """Load profile rows, expanding slash-separated spellings in source order."""
    entries: list[ProfileEntry] = []
    for path in paths:
        with path.open(encoding="utf-8", newline="") as source:
            for row in csv.DictReader(source):
                headword = row["headword"].strip()
                part_of_speech = row["pos"].strip()
                for spelling in headword.split("/"):
                    spelling = spelling.strip()
                    if spelling:
                        entries.append(ProfileEntry(spelling, part_of_speech))
    return tuple(entries)


def load_dictionary(path: Path) -> dict[str, DictionaryEntry]:
    """Load ECDICT, retaining its first attested entry for each spelling."""
    entries: dict[str, DictionaryEntry] = {}
    with path.open(encoding="utf-8", newline="") as source:
        for row in csv.DictReader(source):
            word = row["word"].strip()
            if word:
                entries.setdefault(
                    _key(word),
                    DictionaryEntry(
                        word=word,
                        definition=row["definition"].strip(),
                        translation=row["translation"].strip(),
                        exchange=row["exchange"].strip(),
                    ),
                )
    return entries


def build_entries(
    profiles: Sequence[ProfileEntry],
    dictionary: dict[str, DictionaryEntry],
    wordnet: dict[tuple[str, str], tuple[str, ...]] | None = None,
    aligned: dict[tuple[str, str], list[str]] | None = None,
) -> tuple[tuple[GlossEntry, ...], Metrics]:
    """Create rows where ECDICT supplies at least one usable language gloss."""
    rows: list[GlossEntry] = []
    seen: set[tuple[str, str]] = set()
    duplicates = 0
    english_present = 0
    chinese_present = 0
    both_present = 0
    unmatched = 0
    missing_part_of_speech = 0
    wordnet_fallback = 0
    wordnet = wordnet or {}
    aligned = aligned or {}
    for profile in profiles:
        identity = (_key(profile.spelling), profile.part_of_speech)
        if identity in seen:
            duplicates += 1
            continue
        seen.add(identity)
        if not profile.part_of_speech:
            missing_part_of_speech += 1
        dictionary_entry = dictionary.get(identity[0])
        if dictionary_entry is None:
            unmatched += 1
            continue
        if identity in wordnet:
            english = _wordnet_gloss(wordnet[identity], identity[0])
            wordnet_fallback += bool(english)
        else:
            english = _english_gloss(
                dictionary_entry, identity[0], profile.part_of_speech
            )
        chinese = _chinese_gloss(
            dictionary_entry,
            identity[0],
            profile.part_of_speech,
            aligned.get(identity, []),
        )
        # Retain attested inflections even when a provider must supply both glosses.
        inflections = _inflections(dictionary_entry.exchange, profile.part_of_speech)
        if not english and not chinese and not inflections:
            continue
        if english:
            english_present += 1
        if chinese:
            chinese_present += 1
        if english and chinese:
            both_present += 1
        rows.append(
            GlossEntry(
                spelling=identity[0],
                part_of_speech=profile.part_of_speech,
                english=english,
                chinese=chinese,
                inflections=inflections,
            )
        )
    metrics = Metrics(
        profile_entries=len(profiles),
        duplicate_profile_entries=duplicates,
        written_entries=len(rows),
        english_present=english_present,
        chinese_present=chinese_present,
        both_present=both_present,
        english_missing=len(rows) - english_present,
        chinese_missing=len(rows) - chinese_present,
        unmatched_dictionary_entries=unmatched,
        missing_profile_part_of_speech=missing_part_of_speech,
        wordnet_english_fallback=wordnet_fallback,
    )
    return tuple(rows), metrics


def render(entries: Iterable[GlossEntry]) -> str:
    """Encode records as deterministic UTF-8 TSV with no header."""
    lines = [entry.tsv() for entry in entries]
    return "\n".join(lines) + ("\n" if lines else "")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ecdict", type=Path, required=True)
    parser.add_argument("--profile", type=Path, action="append", required=True)
    parser.add_argument("--wordnet", type=Path, required=True)
    parser.add_argument("--omw", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--context-output", type=Path, default=DEFAULT_CONTEXT_OUTPUT)
    parser.add_argument(
        "--check", action="store_true", help="fail if --output is not reproducible"
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    dictionary = load_dictionary(args.ecdict)
    wordnet, chinese = load_wordnet(args.wordnet, chinese_synsets(args.omw))
    profiles = load_profiles(args.profile)
    entries, metrics = build_entries(profiles, dictionary, wordnet, chinese)
    content = render(entries)
    context_content = render_context_only(
        context_only_spellings(
            profiles,
            wordnet_senses(args.wordnet),
        )
    )
    if args.check:
        expected = ""
        if args.output.is_file():
            expected = args.output.read_text(encoding="utf-8")
        context_expected = ""
        if args.context_output.is_file():
            context_expected = args.context_output.read_text(encoding="utf-8")
        if expected != content or context_expected != context_content:
            message = "generated vocabulary data is stale; rerun build_level_glosses.py"
            raise SystemExit(message)
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(content, encoding="utf-8")
        args.context_output.parent.mkdir(parents=True, exist_ok=True)
        args.context_output.write_text(context_content, encoding="utf-8")
    print(json.dumps(asdict(metrics), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
