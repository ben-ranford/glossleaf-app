import json
from pathlib import Path

import pytest

from glossleaf.selection import (
    AdvancedSettings,
    Profile,
    Selector,
    _default_frequency,
    _LexiconEntry,
    load_profile,
    profile_from_settings,
)


def low_frequency(_: str) -> float:
    return 2.0


def common_frequency(_: str) -> float:
    return 6.0


def test_selects_reviewed_english_hint() -> None:
    selector = Selector(Profile(density="dense"), frequency=low_frequency)

    hints = selector.choose("An eddy spun beside the river rope.")

    assert [(hint.word, hint.lemma, hint.text) for hint in hints] == [
        ("eddy", "eddy", "swirl")
    ]


def test_hint_carries_english_language() -> None:
    selector = Selector(Profile(density="dense"), frequency=low_frequency)

    hints = selector.choose("Brown silt settled in the water.")

    assert [hint.text for hint in hints] == ["fine river mud"]
    assert hints[0].language == "en"


def test_selects_slackened_only_for_line_context() -> None:
    selector = Selector(Profile(density="dense"), frequency=low_frequency)

    assert (
        selector.choose("The line slackened as the pull eased.")[0].text
        == "became less tight"
    )
    assert selector.choose("The schedule slackened after lunch.") == []


def test_selects_starter_vocabulary_in_an_unrelated_passage() -> None:
    selector = Selector(Profile(density="dense"), frequency=low_frequency)

    hints = selector.choose("The weary walker began a long walk through snow.")

    assert [(hint.word, hint.text) for hint in hints] == [("weary", "very tired")]

    selector = Selector(Profile(density="dense"), frequency=low_frequency)
    assert [
        (hint.word, hint.text) for hint in selector.choose("A cairn marked the path.")
    ] == [("cairn", "pile of marker stones")]


def test_skips_names_known_words_common_words_and_missing_context() -> None:
    selector = Selector(
        Profile(known_words=frozenset({"silt"}), density="dense"),
        frequency=low_frequency,
    )

    assert selector.choose("Eddy watched silt settle beside the rope.") == []
    assert (
        Selector(Profile(density="dense"), frequency=low_frequency).choose(
            "Eddy spun in the river."
        )
        == []
    )
    assert (
        Selector(Profile(density="dense"), frequency=common_frequency).choose(
            "An eddy spun in the water."
        )
        == []
    )


def test_allows_an_explicitly_safe_sentence_initial_entry() -> None:
    selector = Selector(Profile(density="dense"), frequency=low_frequency)

    assert [
        (hint.word, hint.text) for hint in selector.choose("Silt settled in the river.")
    ] == [("Silt", "fine river mud")]
    assert (
        Selector(Profile(density="dense"), frequency=low_frequency).choose(
            "An eddy appeared."
        )
        == []
    )


def test_suppresses_repeats_across_text_runs() -> None:
    selector = Selector(Profile(density="dense"), frequency=low_frequency)

    assert [hint.word for hint in selector.choose("An eddy spun in the water.")] == [
        "eddy"
    ]
    assert selector.choose("Another eddy spun in the river.") == []


def test_repetition_is_rejected_across_short_runs() -> None:
    selector = Selector(Profile(density="dense"), frequency=low_frequency)
    filler = " ".join("ordinary" for _ in range(35))

    selector.choose("An eddy spun in the water.")

    assert selector.choose(f"{filler}. Another eddy spun in the river.") == []


def test_allows_repetition_after_a_word_distance() -> None:
    selector = Selector(Profile(density="dense"), frequency=low_frequency)
    filler = " ".join("ordinary" for _ in range(120))

    selector.choose("An eddy spun in the water.")
    assert [
        hint.word for hint in selector.choose(f"{filler}. An eddy spun in the river.")
    ] == ["eddy"]


def test_preserves_source_spans_and_source_order() -> None:
    selector = Selector(Profile(density="dense"), frequency=low_frequency)
    text = (
        "An eddy spun in the water. "
        + "ordinary " * 30
        + "Brown silt settled in the river."
    )

    hints = selector.choose(text)

    assert [hint.word for hint in hints] == ["eddy", "silt"]
    assert [text[hint.start : hint.end] for hint in hints] == ["eddy", "silt"]


@pytest.mark.parametrize("schema_version", [1, 2, 3])
def test_keeps_all_eligible_words_by_default(schema_version: int) -> None:
    profile = Profile(
        schema_version=schema_version,
        reading_level=None if schema_version == 1 else "A1",
    )
    text = "An eddy spun in the water. Fine silt settled in the river."

    selector = Selector(profile, frequency=low_frequency)

    assert [hint.word for hint in selector.choose(text)] == ["eddy", "silt"]


def test_keeps_later_hints_across_short_runs() -> None:
    selector = Selector(Profile(), frequency=low_frequency)

    assert [hint.word for hint in selector.choose("An eddy spun in the water.")] == [
        "eddy"
    ]
    assert [
        hint.word for hint in selector.choose("Fine silt settled in the river.")
    ] == ["silt"]


@pytest.mark.parametrize("schema_version", [1, 2, 3])
def test_explicit_max_hints_caps_distinct_words_across_runs(
    schema_version: int,
) -> None:
    profile = Profile(
        schema_version=schema_version,
        reading_level=None if schema_version == 1 else "A1",
        max_hints=1,
    )
    selector = Selector(profile, frequency=low_frequency)

    assert [hint.word for hint in selector.choose("An eddy spun in the water.")] == [
        "eddy"
    ]
    assert not selector.choose("ordinary " * 150 + "Fine silt settled in the river.")


def test_explicit_density_applies_across_calls() -> None:
    selector = Selector(Profile(density="dense"), frequency=low_frequency)

    assert [hint.word for hint in selector.choose("An eddy spun in the water.")] == [
        "eddy"
    ]
    assert not selector.choose("Fine silt settled in the river.")
    assert [
        hint.word
        for hint in selector.choose(
            "ordinary " * 35 + "Fine silt settled in the river."
        )
    ] == ["silt"]


def test_density_and_max_hints_apply_together() -> None:
    profile = Profile(density="dense", max_hints=1)
    selector = Selector(profile, frequency=low_frequency)
    text = "An eddy spun in the water. " + "ordinary " * 35 + "Fine silt settled."

    assert [hint.word for hint in selector.choose(text)] == ["eddy"]


def test_advanced_selection_defers_limits_until_after_resolution() -> None:
    profile = Profile(
        schema_version=3,
        reading_level="B1",
        density="sparse",
        max_hints=1,
        language="zh-Hans",
        hint_type="translate",
        advanced=AdvancedSettings(enabled=True),
    )

    hints = Selector(profile).choose(
        "We were outmaneuvered. They obfuscated the report."
    )

    assert [(hint.word, hint.text) for hint in hints] == [
        ("outmaneuvered", ""),
        ("obfuscated", ""),
    ]


def test_profile_reads_explicit_hint_limits(tmp_path: Path) -> None:
    path = tmp_path / "reader.toml"
    path.write_text('density = "sparse"\nmax_hints = 20\n', encoding="utf-8")

    assert load_profile(path) == Profile(density="sparse", max_hints=20)


def test_context_guards_match_whole_words() -> None:
    selector = Selector(Profile(density="dense"), frequency=low_frequency)

    assert selector.choose("An eddy appeared underwater.") == []
    assert [hint.word for hint in selector.choose("An eddy spun!")] == ["eddy"]


def test_rejects_hints_that_are_too_long() -> None:
    lexicon = (
        _LexiconEntry(
            lemma="rareword",
            forms=frozenset({"rareword"}),
            context_any=frozenset({"context"}),
            english_hint="x" * 33,
            status="published",
            sentence_initial_safe=False,
            difficulty="B2",
            rating="estimated",
        ),
    )
    selector = Selector(
        Profile(density="dense"), frequency=low_frequency, lexicon=lexicon
    )

    assert selector.choose("A rareword appeared in context.") == []


def test_uses_wordfreq_for_the_default_frequency() -> None:
    assert isinstance(_default_frequency("eddy"), float)


def test_load_profile_defaults(tmp_path: Path) -> None:
    profile_path = tmp_path / "reader.toml"
    profile_path.write_text("", encoding="utf-8")

    assert load_profile(profile_path) == Profile()


@pytest.mark.parametrize(
    ("contents", "message"),
    [
        ('language = "zh-Hans"', "language"),
        ("schema_version = 2", "reading_level"),
        ('placement = "under"', "placement"),
        ("placement = []", "placement"),
        ('density = "many"', "density"),
        ('[density]\nvalue = "sparse"', "density"),
        ("known_words = [1]", "known_words"),
        ('unknown = "value"', "unknown profile keys"),
    ],
)
def test_rejects_invalid_profiles(tmp_path: Path, contents: str, message: str) -> None:
    profile_path = tmp_path / "reader.toml"
    profile_path.write_text(contents, encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        load_profile(profile_path)


def test_loads_complete_profile(tmp_path: Path) -> None:
    profile_path = tmp_path / "reader.toml"
    profile_path.write_text(
        "\n".join(
            [
                "schema_version = 1",
                'language = "en"',
                'placement = "beside"',
                'density = "standard"',
                'known_words = ["Eddy"]',
                "",
            ]
        ),
        encoding="utf-8",
    )

    assert load_profile(profile_path) == Profile(
        schema_version=1,
        language="en",
        placement="beside",
        density="standard",
        known_words=frozenset({"eddy"}),
    )


def test_loads_a_levelled_profile(tmp_path: Path) -> None:
    profile_path = tmp_path / "reader.toml"
    profile_path.write_text(
        "\n".join(
            [
                "schema_version = 2",
                'language = "en"',
                'placement = "above"',
                'density = "dense"',
                'known_words = ["draw a blank"]',
                'reading_level = "B1"',
                "",
            ]
        ),
        encoding="utf-8",
    )

    assert load_profile(profile_path) == Profile(
        schema_version=2,
        language="en",
        placement="above",
        density="dense",
        known_words=frozenset({"draw a blank"}),
        reading_level="B1",
    )


def test_v2_selects_only_words_above_the_reading_level() -> None:
    a1 = Selector(
        Profile(schema_version=2, reading_level="A1", density="dense"),
        frequency=low_frequency,
    )
    b1 = Selector(
        Profile(schema_version=2, reading_level="B1", density="dense"),
        frequency=low_frequency,
    )
    c2 = Selector(
        Profile(schema_version=2, reading_level="C2", density="dense"),
        frequency=low_frequency,
    )

    assert [hint.word.lower() for hint in a1.choose("The moss grew on the stone.")] == [
        "moss"
    ]
    assert [
        hint.word.lower()
        for hint in Selector(
            Profile(schema_version=2, reading_level="A1", density="dense"),
            frequency=low_frequency,
        ).choose("An eddy spun in the river.")
    ] == ["eddy"]
    assert [hint.word.lower() for hint in b1.choose("Brown silt settled.")] == ["silt"]
    assert c2.choose("Henceforth the agreement will apply.") == []


def test_v2_prefers_an_overlapping_phrase_and_known_words_suppress_it() -> None:
    text = "She drew a blank when the question asked for the name."
    profile = Profile(schema_version=2, reading_level="B1", density="dense")

    assert [
        hint.word for hint in Selector(profile, frequency=low_frequency).choose(text)
    ] == ["drew a blank"]
    assert (
        Selector(profile, frequency=low_frequency).choose(text)[0].sense
        == "cannot_remember"
    )
    assert [
        hint.word
        for hint in Selector(
            Profile(
                schema_version=2,
                reading_level="B1",
                density="dense",
                known_words=frozenset({"draw a blank"}),
            ),
            frequency=low_frequency,
        ).choose(text)
    ] == ["blank"]
    assert (
        Selector(
            Profile(
                schema_version=2,
                reading_level="B1",
                density="dense",
                known_words=frozenset({"draw a blank", "blank"}),
            ),
            frequency=low_frequency,
        ).choose(text)
        == []
    )


def test_v2_suppresses_repeated_gloss_across_calls() -> None:
    text = "An eddy spun in the river. " + "ordinary " * 40 + "Brown silt settled."
    selector = Selector(
        Profile(schema_version=2, reading_level="A1", density="dense"),
        frequency=low_frequency,
    )

    assert [hint.word.lower() for hint in selector.choose(text)] == ["eddy", "silt"]
    assert selector.choose("Another eddy spun in the river.") == []


@pytest.mark.parametrize(
    "kwargs",
    [
        {"schema_version": True},
        {"schema_version": 2, "reading_level": "B3"},
        {"schema_version": 1, "reading_level": "B1"},
        {"language": "zh-Hans"},
        {"placement": "under"},
        {"placement": []},
        {"density": "many"},
        {"density": {}},
        {"max_hints": True},
        {"max_hints": 1.5},
        {"max_hints": "3"},
        {"max_hints": 0},
        {"max_hints": -1},
        {"known_words": {"eddy"}},
    ],
)
def test_rejects_invalid_direct_profiles(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        Profile(**kwargs)  # type: ignore[arg-type]


def test_pronunciation_profile_has_optional_source_language(tmp_path: Path) -> None:
    profile_path = tmp_path / "reader.toml"
    profile_path.write_text('schema_version = 2\nhint_type = "pronunciation"\n')
    auto = load_profile(profile_path)
    assert auto.source_language is None
    assert auto.effective_language == "en"
    profile_path.write_text(
        'schema_version = 2\nhint_type = "pronunciation"\nsource_language = "zh-Hant"\n'
    )
    mandarin = load_profile(profile_path)
    assert mandarin.source_language == "zh"
    assert mandarin.effective_language == "zh-Latn-pinyin"
    korean = profile_from_settings(
        {"schema_version": 2, "hint_type": "pronunciation", "source_language": "ko-KR"}
    )
    assert korean.source_language == "ko"
    assert korean.effective_language == "ko-Latn"


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"hint_type": "phonetic"}, "hint_type must be"),
        ({"hint_type": "translate"}, "translation requires schema_version = 2"),
        ({"hint_type": "pronunciation"}, "pronunciation requires schema_version = 2"),
        (
            {"schema_version": 2, "hint_type": "pronunciation", "language": "zh-Hans"},
            "translation target",
        ),
        (
            {"schema_version": 3, "hint_type": "pronunciation", "advanced": {}},
            "Pronunciation is offline",
        ),
        (
            {"schema_version": 2, "hint_type": "pronunciation", "source_language": 1},
            "source_language must be a language tag",
        ),
        ({"source_language": "zh"}, "source_language requires pronunciation"),
    ],
)
def test_rejects_invalid_pronunciation_settings(
    settings: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        profile_from_settings(settings)


def test_starter_lexicon_is_published_and_substantial() -> None:
    lexicon_path = Path(__file__).parents[1] / "src/glossleaf/data/lexicon-v1.json"
    entries = json.loads(lexicon_path.read_text(encoding="utf-8"))

    assert len(entries) >= 20
    assert {entry["status"] for entry in entries} == {"published"}


def test_difficulty_data_is_estimated_and_covers_each_level() -> None:
    data_path = Path(__file__).parents[1] / "src/glossleaf/data/difficulty-v1.json"
    entries = json.loads(data_path.read_text(encoding="utf-8"))

    assert {entry["difficulty"] for entry in entries} == {
        "A1",
        "A2",
        "B1",
        "B2",
        "C1",
        "C2",
    }
    assert {entry["rating"] for entry in entries} == {"estimated"}


def test_rejects_malformed_advanced_profile_settings() -> None:
    with pytest.raises(ValueError, match="schema_version = 3"):
        Profile(schema_version=2, reading_level="A1", advanced=AdvancedSettings())
    with pytest.raises(ValueError, match="must be an object"):
        profile_from_settings({"advanced": []})
    with pytest.raises(ValueError, match="must be booleans"):
        profile_from_settings({"advanced": {"enabled": 1}})
    with pytest.raises(ValueError, match="limits must be positive"):
        AdvancedSettings(cost_limit_nanodollars=0)
    with pytest.raises(ValueError, match="advanced provider"):
        profile_from_settings({"advanced": {"provider": []}})


def test_ungraded_curated_vocab_is_excluded_from_level_selection() -> None:
    entry = _LexiconEntry(
        lemma="example",
        forms=frozenset({"example"}),
        context_any=frozenset(),
        english_hint="sample",
        status="published",
        sentence_initial_safe=True,
        difficulty=None,
    )
    selector = Selector(
        Profile(schema_version=2, reading_level="A1"),
        frequency=low_frequency,
        lexicon=(entry,),
    )
    assert selector.choose("An example here.") == []
