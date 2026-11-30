from copy import deepcopy
from dataclasses import replace

import pytest
from lxml import etree
from test_render import publication

from glossleaf import selection
from glossleaf.locales import (
    Locale,
    TranslationUnavailable,
    locales,
    lookup_translation,
)
from glossleaf.render import XHTML, XML_LANG, apply_plan, plan_book
from glossleaf.selection import Profile, profile_from_settings


def test_define_preserves_saved_target_but_produces_english() -> None:
    config = {
        "schema_version": 2,
        "reading_level": "A1",
        "language": "ar",
        "hint_type": "define",
    }
    saved = deepcopy(config)
    profile = profile_from_settings(config)
    book = publication("<body><p>An eddy spun in the water.</p></body>")
    plan = plan_book(book, profile)
    assert [(c.hint.text, c.hint.language) for c in plan.candidates] == [
        ("swirl", "en")
    ]
    assert profile.language == "ar" and config == saved
    translated = plan_book(book, replace(profile, hint_type="translate"))
    assert translated.candidates[0].hint.text == lookup_translation(
        "circular_water_current", "ar"
    )


@pytest.mark.parametrize("locale", locales(), ids=lambda item: item.tag)
@pytest.mark.parametrize("placement", ["above", "beside"])
def test_every_offline_locale_renders_the_correct_sense(
    locale: Locale, placement: str
) -> None:
    profile = profile_from_settings(
        {
            "schema_version": 2,
            "reading_level": "A1",
            "language": locale.tag,
            "hint_type": "translate",
            "placement": placement,
        }
    )
    book = publication("<body><p>An eddy spun in the water.</p></body>")
    plan = plan_book(book, profile)
    assert len(plan.candidates) == 1
    apply_plan(book, plan)
    root = etree.fromstring(book.entries[book.chapters[0]].data)
    tag = "rt" if placement == "above" else "span"
    hint = root.find(f".//{XHTML}{tag}")
    assert hint is not None
    gloss = lookup_translation("circular_water_current", locale.tag)
    assert hint.text == (gloss if placement == "above" else f" ({gloss})")
    assert hint.get("lang") == hint.get(XML_LANG) == locale.tag
    if locale.direction == "rtl":
        assert hint.get("dir") == "rtl"


def test_invalid_settings_and_no_silent_english_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for settings in (
        {"schema_version": 1, "hint_type": "translate"},
        {"schema_version": 2, "reading_level": "A1", "hint_type": "both"},
        {"schema_version": 2, "reading_level": "A1", "language": "xx"},
        {"schema_version": 2, "reading_level": "A1", "language": []},
    ):
        with pytest.raises(ValueError):
            profile_from_settings(settings)

    def missing(sense: str, tag: str) -> str:
        raise TranslationUnavailable("unavailable")

    monkeypatch.setattr(selection, "lookup_translation", missing)
    profile = Profile(
        schema_version=2, reading_level="A1", language="fr", hint_type="translate"
    )
    book = publication("<body><p>An eddy spun in the water.</p></body>")
    assert not plan_book(book, profile).candidates
