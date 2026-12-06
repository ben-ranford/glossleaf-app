"""Exercise the packaged vocabulary through the reader's profile."""

from dataclasses import replace

import pytest

from glossleaf.selection import AdvancedSettings, Profile, ReadingLevel, Selector
from glossleaf.vocabulary import vocabulary


def translated(level: ReadingLevel = "B1") -> Profile:
    return Profile(
        schema_version=3,
        language="zh-Hans",
        hint_type="translate",
        reading_level=level,
    )


def test_real_inflection_obeys_reading_level_and_known_words() -> None:
    text = "We saw two aquaria."
    profile = translated()
    hint = Selector(profile).choose(text)[0]
    assert (hint.word, hint.lemma, hint.language) == (
        "aquaria",
        "aquarium",
        "zh-Hans",
    )
    assert text[hint.start : hint.end] == hint.word
    assert any("\u4e00" <= ch <= "\u9fff" for ch in hint.text)
    assert not Selector(translated("C1")).choose("Two aquaria.")
    assert not Selector(replace(profile, known_words=frozenset({"aquarium"}))).choose(
        "Two aquaria."
    )


def test_variants_multiword_punctuation_and_boundaries() -> None:
    data = vocabulary()
    for spelling in ["scrutinize", "scrutinise"]:
        assert any(word.lemma == "scrutinize" for word in data.words[spelling])
    assert "vice president" in [
        m.group() for m, _ in data.matches("a vice president and a vice presidency")
    ]
    assert any(
        m.group() == "vice\npresident" for m, _ in data.matches("vice\npresident")
    )
    assert not Selector(translated()).choose("a constraint", inline_boundaries=[5])
    assert all(m.group() != "constraint" for m, _ in data.matches("unconstrained"))
    assert not Selector(translated()).choose("a Constraint")


@pytest.mark.parametrize("language", ["ar", "fr", "zh-Hant"])
def test_provider_only_glosses_require_explicit_advanced_mode(language: str) -> None:
    profile = replace(translated(), language=language)
    assert not Selector(profile).choose("a constraint")
    advanced = replace(profile, advanced=AdvancedSettings(enabled=True))
    hint = Selector(advanced).choose("a constraint")[0]
    assert (hint.word, hint.text, hint.language) == ("constraint", "", language)


def test_earliest_rating_suppresses_familiar_homographs() -> None:
    assert not Selector(translated()).choose("a group")


def test_polysemous_word_requires_a_contextual_gloss() -> None:
    profile = translated()
    assert not Selector(profile).choose("the hack")
    model = replace(profile, advanced=AdvancedSettings(enabled=True))
    hint = Selector(model).choose("the hack")[0]
    assert (hint.lemma, hint.text) == ("hack", "")


@pytest.mark.parametrize("mode", ["en", "zh-Hans"])
@pytest.mark.parametrize("skip", [False, True])
def test_resolve_and_render_a_context_only_word(mode: str, skip: bool) -> None:
    import json

    from lxml import etree
    from test_render import publication

    from glossleaf.advanced import resolve_advanced
    from glossleaf.render import XHTML, apply_plan, plan_book

    book = publication("<body><p>The hack worked.</p></body>")
    profile = replace(
        translated(),
        hint_type="define" if mode == "en" else "translate",
        advanced=AdvancedSettings(enabled=True, provider="lmstudio"),
    )
    plan = plan_book(book, profile)
    assert [(c.hint.word, c.hint.text) for c in plan.candidates] == [("hack", "")]
    gloss = "a clever shortcut" if mode == "en" else "巧妙的做法"

    def respond(payload: dict[str, object]) -> str:
        assert payload["language"] == mode
        assert payload["terms"] == [{"id": "w1", "phrase": "hack"}]
        return json.dumps(
            {"records": [{"id": "w1", "gloss": None if skip else gloss, "skip": skip}]}
        )

    result = resolve_advanced(book, plan, model="local-model", dispatch=respond)
    apply_plan(book, result.plan)
    chapter = etree.fromstring(book.entries[book.chapters[0]].data)
    assert [(rt.text, rt.get("lang")) for rt in chapter.iter(XHTML + "rt")] == (
        [] if skip else [(gloss, mode)]
    )


@pytest.mark.parametrize(
    ("text", "word"),
    [
        ("The service must compile source code.", "compile"),
        ("The system integration completed.", "integration"),
        ("The build compiled the source.", "compiled"),
        ("She had to cope with the pressure.", "cope"),
        ("The legacy system was updated.", "legacy"),
    ],
)
def test_ambiguous_wordnet_spellings_require_contextual_resolution(
    text: str, word: str
) -> None:
    assert not Selector(translated()).choose(text)

    profile = replace(translated(), advanced=AdvancedSettings(enabled=True))
    hints = Selector(profile).choose(text)
    assert [(hint.word, hint.text) for hint in hints] == [(word, "")]


@pytest.mark.parametrize("word", ["stock", "stocks"])
def test_common_graded_headwords_and_their_inflections_skip_hints(word: str) -> None:
    profile = replace(translated("B2"), advanced=AdvancedSettings(enabled=True))

    hints = Selector(profile).choose(f"After we were outmaneuvered, the {word} fell.")

    assert [(hint.word, hint.text) for hint in hints] == [("outmaneuvered", "")]


def test_advanced_considers_unlisted_attested_words_across_passages() -> None:
    text = "We were outmaneuvered. They obfuscated the report."
    profile = translated()

    assert Selector(profile).choose(text) == []

    selector = Selector(replace(profile, advanced=AdvancedSettings(enabled=True)))
    assert [(hint.word, hint.text) for hint in selector.choose(text)] == [
        ("outmaneuvered", ""),
        ("obfuscated", ""),
    ]
    assert selector.choose("We were again outmaneuvered.") == []


def test_unlisted_candidates_skip_identifiers_and_known_words() -> None:
    profile = replace(
        translated(),
        known_words=frozenset({"outmaneuvered"}),
        advanced=AdvancedSettings(enabled=True),
    )
    text = (
        "The manager met Marcellus at OpenDesk, with TEAM42 and svc_core. "
        "We were outmaneuvered. They were outmanoeuvred."
    )

    hints = Selector(profile).choose(text)

    assert [(hint.word, hint.text) for hint in hints] == [("outmanoeuvred", "")]


@pytest.mark.parametrize(
    ("passage", "words"),
    [
        ("“Aggrieved, she called the timekeeper.”", ["Aggrieved", "timekeeper"]),
        ("The bottleneck caused an outage.", ["bottleneck", "outage"]),
        ("The elk ate an awn by the fen.", ["elk", "awn", "fen"]),
    ],
)
def test_advanced_candidates_do_not_depend_on_frequency(
    passage: str, words: list[str]
) -> None:
    profile = replace(translated("B2"), advanced=AdvancedSettings(enabled=True))

    def frequency(_: str) -> float:
        pytest.fail("Advanced candidate selection queried word frequency")

    hints = Selector(profile, frequency=frequency).choose(passage)
    assert [(hint.word, hint.text) for hint in hints] == [(word, "") for word in words]


def test_unlisted_candidate_respects_inline_boundaries_and_repeats() -> None:
    profile = replace(translated("B2"), advanced=AdvancedSettings(enabled=True))
    selector = Selector(profile)

    assert selector.choose("The aggrieved clerk spoke.", inline_boundaries=[8]) == []
    assert [hint.word for hint in selector.choose("The aggrieved clerk spoke.")] == [
        "aggrieved"
    ]
    assert selector.choose("The aggrieved clerk spoke again.") == []
