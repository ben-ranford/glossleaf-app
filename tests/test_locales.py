import json
from importlib import import_module
from pathlib import Path

import pytest

from glossleaf.locales import (
    TranslationUnavailable,
    UnknownLocale,
    locale_for,
    locales,
    lookup_translation,
)


def _published_senses() -> set[str]:
    path = Path(__file__).parents[1] / "src/glossleaf/data/lexicon-v1.json"
    return {
        entry["sense"]
        for entry in json.loads(path.read_text(encoding="utf-8"))
        if entry["status"] == "published"
    }


@pytest.fixture
def isolated_catalogue() -> object:
    catalogue = import_module("glossleaf.locales")

    catalogue._catalogue.cache_clear()
    yield catalogue
    catalogue._catalogue.cache_clear()


def test_catalogue_covers_the_initial_language_choices() -> None:
    choices = locales()
    assert len(choices) == 31
    assert {choice.tag for choice in choices} == {
        "ar",
        "bn",
        "de",
        "en",
        "es",
        "fa",
        "fil",
        "fr",
        "gu",
        "hi",
        "id",
        "it",
        "ja",
        "ko",
        "ms",
        "mr",
        "nl",
        "pa",
        "pl",
        "pt",
        "ru",
        "sw",
        "ta",
        "te",
        "th",
        "tr",
        "uk",
        "ur",
        "vi",
        "zh-Hans",
        "zh-Hant",
    }
    assert locale_for("ar").direction == "rtl"
    assert locale_for("zh-Hans").autonym == "简体中文"
    assert locale_for("zh-Hant").autonym == "繁體中文"


@pytest.mark.parametrize("tag", [locale.tag for locale in locales()])
def test_each_catalogue_locale_has_core_sense_specific_glosses(tag: str) -> None:
    assert lookup_translation("circular_water_current", tag)
    assert lookup_translation("fine_sediment", tag)
    assert lookup_translation("become_less_tight", tag)
    assert lookup_translation("lost_temper", tag)
    assert lookup_translation("cannot_remember", tag)
    assert lookup_translation("uncertain", tag)


@pytest.mark.parametrize("tag", [locale.tag for locale in locales()])
def test_each_catalogue_locale_covers_every_published_word_sense(tag: str) -> None:
    assert all(lookup_translation(sense, tag) for sense in _published_senses())


def test_lookup_requires_an_exact_supported_tag() -> None:
    with pytest.raises(UnknownLocale, match="unknown hint locale"):
        locale_for("zh")
    with pytest.raises(UnknownLocale, match="unknown hint locale"):
        lookup_translation("fine_sediment", "pt-BR")


def test_lookup_never_substitutes_another_sense_or_language() -> None:
    assert lookup_translation("fine_sediment", "es") == "lodo fino del río"
    with pytest.raises(TranslationUnavailable, match="no offline translation"):
        lookup_translation("unpublished_sense", "es")


def test_catalogue_data_is_valid_json_and_mentions_its_provenance() -> None:
    path = Path(__file__).parents[1] / "src/glossleaf/data/hint-locales-v1.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["version"] == 1
    assert "Original Glossleaf" in data["provenance"]


def test_word_translation_data_is_complete_and_marks_draft_review_status() -> None:
    path = Path(__file__).parents[1] / "src/glossleaf/data/word-translations-v1.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["version"] == 1
    assert "Native-speaker review pending" in data["provenance"]
    assert set(data["translations"]) == {locale.tag for locale in locales()}
    fixture_path = Path(__file__).parents[1] / "src/glossleaf/data/hint-locales-v1.json"
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    core = {entry["tag"]: set(entry["translations"]) for entry in fixture["locales"]}
    assert all(
        core[tag] | set(values) == _published_senses()
        for tag, values in data["translations"].items()
    )


def test_catalogue_rejects_an_incompatible_locale_version(
    tmp_path: Path, isolated_catalogue: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalogue = import_module("glossleaf.locales")

    data = json.loads(catalogue._data_path().read_text(encoding="utf-8"))
    data["version"] = 2
    path = tmp_path / "hint-locales-v1.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(catalogue, "_data_path", lambda: path)
    with pytest.raises(ValueError, match="unsupported hint locale data version"):
        catalogue.locales()


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("duplicate", None, "duplicate locale tag"),
        ("direction", "sideways", "invalid text direction"),
        ("tag", "", "locale tags and autonyms"),
    ],
)
def test_catalogue_rejects_invalid_locale_entries(
    tmp_path: Path,
    isolated_catalogue: object,
    monkeypatch: pytest.MonkeyPatch,
    field: str,
    value: str | None,
    message: str,
) -> None:
    catalogue = import_module("glossleaf.locales")

    data = json.loads(catalogue._data_path().read_text(encoding="utf-8"))
    if field == "duplicate":
        data["locales"].append(data["locales"][0].copy())
    else:
        data["locales"][0][field] = value
    path = tmp_path / "hint-locales-v1.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(catalogue, "_data_path", lambda: path)
    with pytest.raises(ValueError, match=message):
        catalogue.locales()


def test_catalogue_rejects_an_incompatible_idiom_version(
    tmp_path: Path, isolated_catalogue: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalogue = import_module("glossleaf.locales")

    data = json.loads(catalogue._idiom_path().read_text(encoding="utf-8"))
    data["version"] = 2
    path = tmp_path / "hint-idioms-v1.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(catalogue, "_idiom_path", lambda: path)
    with pytest.raises(ValueError, match="unsupported hint idiom data version"):
        catalogue.locales()


def test_catalogue_rejects_idiom_entries_without_each_locale(
    tmp_path: Path, isolated_catalogue: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalogue = import_module("glossleaf.locales")

    data = json.loads(catalogue._idiom_path().read_text(encoding="utf-8"))
    data["translations"].pop("en")
    path = tmp_path / "hint-idioms-v1.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(catalogue, "_idiom_path", lambda: path)
    with pytest.raises(
        ValueError, match="idiom translations must cover every hint locale"
    ):
        catalogue.locales()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            lambda data: data.update(version=2),
            "unsupported word translation data version",
        ),
        (
            lambda data: data["translations"].pop("en"),
            "word translations must cover every hint locale",
        ),
        (
            lambda data: data["translations"]["en"].pop("coarse_fern"),
            "word translations must cover every published sense",
        ),
    ],
)
def test_catalogue_rejects_incomplete_word_translations(
    tmp_path: Path,
    isolated_catalogue: object,
    monkeypatch: pytest.MonkeyPatch,
    change: object,
    message: str,
) -> None:
    catalogue = import_module("glossleaf.locales")

    data = json.loads(catalogue._word_path().read_text(encoding="utf-8"))
    assert callable(change)
    change(data)
    path = tmp_path / "word-translations-v1.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(catalogue, "_word_path", lambda: path)
    with pytest.raises(ValueError, match=message):
        catalogue.locales()


def test_lookup_rejects_markup_in_local_gloss(
    tmp_path: Path, isolated_catalogue: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalogue = import_module("glossleaf.locales")

    data = json.loads(catalogue._data_path().read_text(encoding="utf-8"))
    data["locales"][0]["translations"]["circular_water_current"] = "bad<text"
    path = tmp_path / "hint-locales-v1.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(catalogue, "_data_path", lambda: path)
    with pytest.raises(TranslationUnavailable, match="invalid offline translation"):
        catalogue.lookup_translation("circular_water_current", "en")
