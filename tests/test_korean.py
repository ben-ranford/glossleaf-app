import unicodedata

import pytest

from glossleaf.korean import romanize_hangul


@pytest.mark.parametrize(
    ("word", "reading"),
    [
        ("서울", "seoul"),
        ("한국", "hanguk"),
        ("합니다", "hamnida"),
        ("국민", "gungmin"),
        ("독립", "dongnip"),
        ("별내", "byeollae"),
        ("달리다", "dallida"),
        ("신라", "silla"),
        ("같이", "gachi"),
        ("먹어", "meogeo"),
        ("읽어요", "ilgeoyo"),
        ("많아", "mana"),
        ("씻어", "ssiseo"),
        ("좋고", "joko"),
        ("굳히다", "guchida"),
        ("잡혀", "japyeo"),
        ("은행", "eunhaeng"),
        ("강아지", "gangaji"),
    ],
)
def test_korean_reading(word: str, reading: str) -> None:
    assert romanize_hangul(word) == reading
    assert romanize_hangul(unicodedata.normalize("NFD", word)) == reading
