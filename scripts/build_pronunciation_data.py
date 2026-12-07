"""Extract a reproducible reading subset from Unihan and CC-CEDICT."""

from __future__ import annotations

import argparse
import gzip
import re
import unicodedata
from pathlib import Path
from zipfile import ZipFile

from glossleaf.pronunciation import HAN

_HAN_WORD = re.compile(f"[{HAN}]+")
_CEDICT_ENTRY = re.compile(
    r"^(\S+) (\S+) \[([a-zA-Z:üÜêÊ ]+[1-5](?: [a-zA-Z:üÜêÊ ]+[1-5])*)\] /"
)
_PINYIN_SYLLABLE = re.compile(r"[a-züê]+[1-5]")
_TONE_MARKS = ("", "\u0304", "\u0301", "\u030c", "\u0300", "")


def _tone(syllable: str) -> str:
    word = syllable[:-1].lower().replace("u:", "ü").replace("v", "ü")
    tone = int(syllable[-1])
    # Pinyin marks a, then e, then the o in ou, or the final vowel.
    for preferred in ("a", "e", "ou"):
        if preferred in word:
            position = word.index(preferred)
            break
    else:
        position = max(
            (i for i, char in enumerate(word) if char in "iouüê"), default=-1
        )
    if position == -1:
        position = 0 if word == "ng" else len(word) - 1
    end = position + 1
    return unicodedata.normalize("NFC", word[:end] + _TONE_MARKS[tone] + word[end:])


def _unihan(path: Path) -> dict[str, str]:
    with ZipFile(path) as archive:
        text = archive.read("Unihan_Readings.txt").decode("utf-8")
    rows: dict[str, str] = {}
    for line in text.splitlines():
        if "\tkMandarin\t" in line:
            code, _, readings = line.split("\t")
            rows[chr(int(code[2:], 16))] = readings.split()[0]
    return rows


def _cedict(path: Path) -> dict[str, str]:
    rows: dict[str, str] = {}
    with gzip.open(path, "rt", encoding="utf-8") as source:
        for line in source:
            if not (entry := _CEDICT_ENTRY.match(line)):
                continue
            traditional, simplified, pinyin = entry.groups()
            syllables = pinyin.lower().replace("u:", "ü").replace("v", "ü").split()
            if not all(_PINYIN_SYLLABLE.fullmatch(syllable) for syllable in syllables):
                continue
            reading = " ".join(map(_tone, syllables))
            for word in (traditional, simplified):
                if len(word) == len(syllables) > 1 and _HAN_WORD.fullmatch(word):
                    rows.setdefault(word, reading)
    return rows


def _write(rows: dict[str, str], path: Path) -> None:
    content = "".join(f"{key}\t{rows[key]}\n" for key in sorted(rows))
    with (
        path.open("wb") as stream,
        gzip.GzipFile(filename="", mode="wb", fileobj=stream, mtime=0) as archive,
    ):
        archive.write(content.encode("utf-8"))
    print(f"{len(rows):,} readings in {path}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("unihan", type=Path, help="Unicode Unihan ZIP")
    parser.add_argument("cedict", type=Path, help="CC-CEDICT version 1 GZip")
    parser.add_argument("--output", type=Path, default=Path("src/glossleaf/data"))
    args = parser.parse_args()
    _write(_unihan(args.unihan), args.output / "pinyin-unihan.tsv.gz")
    _write(_cedict(args.cedict), args.output / "pinyin-cedict.tsv.gz")


if __name__ == "__main__":
    main()
