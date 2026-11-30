from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from zipfile import ZipFile

SCRIPT = Path(__file__).parents[1] / "scripts/build_level_glosses.py"
SPEC = importlib.util.spec_from_file_location("build_level_glosses", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
builder = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = builder
SPEC.loader.exec_module(builder)


def test_build_entries_expands_variants_and_preserves_attested_inflections() -> None:
    profiles = (
        builder.ProfileEntry("color", "noun"),
        builder.ProfileEntry("colour", "noun"),
        builder.ProfileEntry("color", "noun"),
    )
    dictionary = {
        "color": builder.DictionaryEntry(
            word="color",
            definition="n. a visual attribute",
            translation="n. 颜色；色彩",
            exchange="s:colors/i:coloring/p:colored",
        ),
        "colour": builder.DictionaryEntry(
            word="colour",
            definition="n. the hue of light",
            translation="n. 颜色；色彩",
            exchange="s:colours/i:colouring/p:coloured",
        ),
    }

    entries, metrics = builder.build_entries(
        profiles, dictionary, aligned={(k, "noun"): ["颜色"] for k in dictionary}
    )

    assert [entry.tsv() for entry in entries] == [
        "color\tnoun\ta visual attribute\t颜色\tcolors",
        "colour\tnoun\tthe hue of light\t颜色\tcolours",
    ]
    assert metrics.duplicate_profile_entries == 1
    assert metrics.both_present == 2


def test_wordnet_fallback_uses_a_pos_matched_synonym() -> None:
    profiles = (builder.ProfileEntry("abandon", "verb"),)
    dictionary = {
        "abandon": builder.DictionaryEntry(
            word="abandon",
            definition="v. a definition which is much too long to display safely",
            translation="v. 放弃",
            exchange="p:abandoned/d:abandoned/i:abandoning/3:abandons/0:abandon",
        )
    }
    wordnet = {("abandon", "verb"): ("abandon", "forsake")}

    entries, metrics = builder.build_entries(profiles, dictionary, wordnet)

    assert entries[0].english == "forsake"
    assert entries[0].inflections == (
        "abandoned",
        "abandoning",
        "abandons",
    )
    assert metrics.wordnet_english_fallback == 1


def test_long_or_echoed_glosses_are_empty_not_truncated() -> None:
    entry = builder.DictionaryEntry(
        word="abandon",
        definition="abandon",
        translation="n. " + "很" * 33,
        exchange="",
    )

    assert builder._english_gloss(entry, "abandon", "noun") == ""
    assert builder._chinese_gloss(entry, "abandon", "noun") == ""


def test_render_has_no_header_and_uses_empty_language_field() -> None:
    content = builder.render(
        (
            builder.GlossEntry(
                spelling="idea",
                part_of_speech="noun",
                english="thought",
                chinese="",
                inflections=(),
            ),
        )
    )

    assert content == 'idea\tnoun\tthought\t""\t""\n'


def test_context_only_spellings_are_lowercase_unique_and_sorted() -> None:
    profiles = (
        builder.ProfileEntry("Hack", "noun"),
        builder.ProfileEntry("hack", "verb"),
        builder.ProfileEntry("clear", "adjective"),
    )
    senses = {
        "hack": builder.WordNetSenses((1, 2)),
        "clear": builder.WordNetSenses((1,)),
        "quiet": builder.WordNetSenses((1, 1)),
    }

    assert builder.context_only_spellings(profiles, senses) == ("hack",)
    assert builder.render_context_only(("hack",)) == "hack\n"


def test_wordnet_senses_include_multiple_parts_of_speech_and_domains(
    tmp_path: Path,
) -> None:
    archive = tmp_path / "wordnet.zip"
    with ZipFile(archive, "w") as source:
        source.writestr(
            "wordnet/index.noun",
            "integration n 3 0 3 3 1 2 3\nlegacy n 1 2 @ ;c 1 1 1\n",
        )
        source.writestr("wordnet/index.verb", "compile v 3 0 3 3 1 2 3\n")
        source.writestr("wordnet/index.adj", "clear a 1 0 1 1 1\n")
        source.writestr("wordnet/index.adv", "clear r 1 0 1 1 1\n")

    senses = builder.wordnet_senses(archive)

    assert senses == {
        "clear": builder.WordNetSenses((1, 1)),
        "compile": builder.WordNetSenses((3,)),
        "integration": builder.WordNetSenses((3,)),
        "legacy": builder.WordNetSenses((1,), domain_restricted=True),
    }


def test_chinese_uses_sense_alignment_and_abstains_on_disagreement() -> None:
    entry = builder.DictionaryEntry("cope", "", "vi. 竞争, 应付", "")
    assert builder._chinese_gloss(entry, "cope", "verb", ["处理", "对付"]) == "对付"
    assert builder._chinese_gloss(entry, "cope", "verb", ["办理", "设法"]) == ""
