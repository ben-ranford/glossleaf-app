"""Romanize modern Hangul with the regular within-word sound changes of Korean."""

from __future__ import annotations

import unicodedata

# Unicode Hangul syllables encode an onset, vowel and optional final in this order.
_ONSETS = (*"g kk n d tt r m b pp s ss".split(), "", *"j jj ch k t p h".split())
_VOWELS = tuple("a ae ya yae eo e yeo ye o wa wae oe yo u wo we wi yu eu ui i".split())
_FINALS = ("", *"ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ")

# Each final has a word-final reading and two readings before a vowel:
# the part that stays on its syllable and the part that links to the next.
_FINAL_READINGS = {
    "": ("", "", ""),
    "ㄱ": ("k", "", "g"),
    "ㄲ": ("k", "", "kk"),
    "ㄳ": ("k", "k", "s"),
    "ㄴ": ("n", "", "n"),
    "ㄵ": ("n", "n", "j"),
    "ㄶ": ("n", "", "n"),
    "ㄷ": ("t", "", "d"),
    "ㄹ": ("l", "", "r"),
    "ㄺ": ("k", "l", "g"),
    "ㄻ": ("m", "l", "m"),
    "ㄼ": ("l", "l", "b"),
    "ㄽ": ("l", "l", "s"),
    "ㄾ": ("l", "l", "t"),
    "ㄿ": ("p", "l", "p"),
    "ㅀ": ("l", "", "r"),
    "ㅁ": ("m", "", "m"),
    "ㅂ": ("p", "", "b"),
    "ㅄ": ("p", "p", "s"),
    "ㅅ": ("t", "", "s"),
    "ㅆ": ("t", "", "ss"),
    "ㅇ": ("ng", "ng", ""),
    "ㅈ": ("t", "", "j"),
    "ㅊ": ("t", "", "ch"),
    "ㅋ": ("k", "", "k"),
    "ㅌ": ("t", "", "t"),
    "ㅍ": ("p", "", "p"),
    "ㅎ": ("t", "", ""),
}
_ASPIRATE = {"g": "k", "d": "t", "b": "p", "j": "ch"}
_NASAL = {"k": "ng", "t": "n", "p": "m"}


def _boundary(final: str, onset: str, vowel: str) -> tuple[str, str]:
    coda, residual, linking = _FINAL_READINGS[final]
    if not final:
        return "", onset
    if not onset:
        onset = linking
        if vowel == "i":
            onset = {"d": "j", "t": "ch"}.get(onset, onset)
        return residual, onset
    if final in {"ㅎ", "ㄶ", "ㅀ"} and onset in _ASPIRATE:
        return {"ㅎ": "", "ㄶ": "n", "ㅀ": "l"}[final], _ASPIRATE[onset]
    if onset == "h" and linking in _ASPIRATE:
        aspirated = _ASPIRATE[linking]
        return residual, "ch" if aspirated == "t" and vowel == "i" else aspirated
    if (coda, onset) in {("l", "n"), ("l", "r"), ("n", "r")}:
        return "l", "l"
    if onset == "r" and coda in {"k", "p", "t", "m", "ng"}:
        onset = "n"
    if onset in {"n", "m"}:
        coda = _NASAL.get(coda, coda)
    return coda, onset


def romanize_hangul(word: str) -> str:
    """Read a run of modern Hangul syllables in lowercase Latin letters."""
    parts: list[str] = []
    previous = ""
    for character in unicodedata.normalize("NFC", word):
        onset_vowel, final = divmod(ord(character) - 0xAC00, 28)
        initial, medial = divmod(onset_vowel, 21)
        vowel = _VOWELS[medial]
        coda, onset = _boundary(previous, _ONSETS[initial], vowel)
        parts.extend((coda, onset, vowel))
        previous = _FINALS[final]
    parts.append(_FINAL_READINGS[previous][0])
    return "".join(parts)
