"""Exercise offline pronunciation from EPUB text through the renderer."""

from dataclasses import replace
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest

from glossleaf.archive import Book, EPUBError, parse_xhtml
from glossleaf.preview import compare, sample_bytes
from glossleaf.pronunciation import pronunciation_language, pronunciation_readings
from glossleaf.render import XHTML, XML_LANG, apply_plan, plan_book
from glossleaf.reprocess import prior_hints
from glossleaf.selection import Profile


def publication(
    path: Path,
    content: str,
    *,
    book_language: str = "zh",
    xhtml_language: str | None = None,
) -> Path:
    with (
        ZipFile(BytesIO(sample_bytes())) as fixture,
        ZipFile(path, "w") as archive,
    ):
        for entry in fixture.infolist():
            data = fixture.read(entry)
            if entry.filename == "book.opf":
                data = data.replace(
                    b"<dc:language>en</dc:language>",
                    f"<dc:language>{book_language}</dc:language>".encode(),
                )
            elif entry.filename == "chapter.xhtml":
                tag = (
                    f' lang="{xhtml_language}" xml:lang="{xhtml_language}"'
                    if xhtml_language is not None
                    else ""
                )
                data = (
                    f'<html xmlns="{XHTML[1:-1]}"{tag}><head><title>Example</title>'
                    f"</head>{content}</html>"
                ).encode()
            archive.writestr(entry, data)
    return path


def profile() -> Profile:
    return Profile(schema_version=2, hint_type="pronunciation")


def pairs(source: str, language: str = "zh") -> list[tuple[str, str]]:
    return [
        (source[reading.start : reading.end], reading.text)
        for group in pronunciation_readings(source, language)
        for reading in group
    ]


@pytest.mark.parametrize(
    ("tag", "canonical"),
    [(" zh-Hans-CN ", "zh"), ("cmn-Hant-TW", "zh"), ("ko-Kore-KR", "ko")],
)
def test_supported_regional_tags(tag: str, canonical: str) -> None:
    assert pronunciation_language(tag) == canonical


@pytest.mark.parametrize("tag", ["zh-yue", "yue", "zh-Latn-pinyin", "ja", "en"])
def test_other_languages_and_latin_readings_are_not_selected(tag: str) -> None:
    with pytest.raises(ValueError, match="Unsupported pronunciation source language"):
        pronunciation_language(tag)


@pytest.mark.parametrize(
    ("source", "forms"),
    [
        ("银行，自行车。重新？重要！音乐！快乐。", ("银", "车", "乐")),
        ("銀行，自行車。重新？重要！音樂！快樂。", ("銀", "車", "樂")),
    ],
)
def test_mandarin_picks_readings_by_phrase_in_both_scripts(
    source: str, forms: tuple[str, str, str]
) -> None:
    bank, vehicle, music = forms
    assert pairs(source) == [
        (bank, "yín"),
        ("行", "háng"),
        ("自", "zì"),
        ("行", "xíng"),
        (vehicle, "chē"),
        ("重", "chóng"),
        ("新", "xīn"),
        ("重", "zhòng"),
        ("要", "yào"),
        ("音", "yīn"),
        (music, "yuè"),
        ("快", "kuài"),
        (music, "lè"),
    ]


def test_variation_selectors_and_unknown_ideographs_do_not_shift_readings() -> None:
    assert pairs("A銀\ufe00行\U0003347f，去。") == [
        ("銀\ufe00", "yín"),
        ("行", "háng"),
        ("去", "qù"),
    ]


def test_preview_and_ruby_share_word_context_and_source_structure(
    tmp_path: Path,
) -> None:
    body = (
        "<body><p>我去銀<em>行</em>。既有<ruby>音<rt>yīn</rt></ruby>樂。"
        '<span xml:lang="ja" lang="ja">日本語</span> Alt 123.'
        '<span lang="zh-Hant">銀行</span></p>'
        '<p hidden="">銀行</p><h2>銀行</h2></body>'
    )
    path = publication(
        tmp_path / "mixed.epub", body, book_language="zh-Hant", xhtml_language="zh-Hant"
    )
    with pytest.raises(EPUBError, match="declare English"):
        Book.read(path)
    book = Book.read(path, pronunciation=True)
    assert book.languages == ("zh-Hant",)
    plan = plan_book(book, profile())
    assert not plan.override_source_language
    assert plan.profile.effective_language == "zh-Latn-pinyin"
    excerpt, segments = compare(book, plan)
    assert excerpt == "我去銀行。既有"
    assert isinstance(segments, list)
    assert next(row["hint"] for row in segments if row["text"] == "行") == "háng"

    chapter = book.chapters[0]
    apply_plan(book, plan)
    root = parse_xhtml(book.entries[chapter].data, entry_name=chapter)
    p = root.find(f".//{XHTML}p")
    assert p is not None
    inside_em = p.find(f"{XHTML}em/{XHTML}ruby/{XHTML}rt")
    assert inside_em is not None and inside_em.text == "háng"
    assert inside_em.get(XML_LANG) == inside_em.get("lang") == "zh-Latn-pinyin"
    assert not inside_em.get("dir")
    assert p.findtext(f'{XHTML}span[@lang="ja"]') == "日本語"
    native = p.find(f'{XHTML}ruby/{XHTML}rt[.="yīn"]')
    assert native is not None and not native.attrib


def test_explicit_override_repairs_bad_metadata_but_keeps_inline_scopes(
    tmp_path: Path,
) -> None:
    path = publication(
        tmp_path / "mislabeled.epub",
        '<body lang="en"><p>銀行 <em lang="ja">銀行</em>。<b>工作</b>。</p></body>',
        book_language="en",
        xhtml_language="en",
    )
    book = Book.read(path, pronunciation=True)
    with pytest.raises(ValueError, match="Select a pronunciation source language"):
        plan_book(book, profile())
    plan = plan_book(book, replace(profile(), source_language="zh-Hant"))
    assert plan.override_source_language and plan.profile.source_language == "zh"
    assert [item.hint.word for item in plan.candidates] == ["銀", "行", "工", "作"]
    assert compare(book, plan)[0] == "銀行 "
    apply_plan(book, plan)
    chapter = book.chapters[0]
    root = parse_xhtml(book.entries[chapter].data, entry_name=chapter)
    assert root.findtext(f".//{XHTML}em") == "銀行"


def test_auto_mode_keeps_explicit_target_island_in_foreign_chapter(
    tmp_path: Path,
) -> None:
    path = publication(
        tmp_path / "island.epub",
        '<body><p>Lead <span lang="zh-Hans">银行</span> 自行车</p></body>',
        xhtml_language="en",
    )
    book = Book.read(path, pronunciation=True)
    plan = plan_book(book, profile())
    assert compare(book, plan)[0] == "银行"
    assert [item.hint.text for item in plan.candidates] == ["yín", "háng"]


def test_auto_mode_requests_a_choice_for_two_supported_languages(
    tmp_path: Path,
) -> None:
    path = publication(
        tmp_path / "multilingual.epub",
        "<body><p>銀行 한국</p></body>",
        book_language="zh</dc:language><dc:language>ko",
    )
    book = Book.read(path, pronunciation=True)
    with pytest.raises(ValueError, match="Select a pronunciation source language"):
        plan_book(book, profile())
    korean = plan_book(book, replace(profile(), source_language="ko"))
    assert [(item.hint.word, item.hint.text) for item in korean.candidates] == [
        ("한국", "hanguk"),
    ]


def test_cumulative_limits_known_words_and_formatting_boundaries(
    tmp_path: Path,
) -> None:
    path = publication(
        tmp_path / "limits.epub",
        "<body><p>銀行的。</p><p>銀<em>\ufe00</em>行，音乐。</p><p>銀行。</p><p>北京。</p></body>",
    )
    book = Book.read(path, pronunciation=True)
    plan = plan_book(
        book,
        replace(profile(), max_hints=2, known_words=frozenset({"銀行", "的", "音"})),
    )
    assert [item.hint.text for item in plan.candidates] == ["háng", "yuè"]


def test_reprocess_matches_only_current_readings_at_same_positions(
    tmp_path: Path,
) -> None:
    path = publication(
        tmp_path / "reprocess.epub",
        '<body lang="en"><p>銀行。</p></body>',
        book_language="en",
    )
    book = Book.read(path, pronunciation=True)
    plan = plan_book(book, replace(profile(), source_language="zh", placement="beside"))
    updated_path = tmp_path / "updated.epub"
    annotated = replace(book, entries=dict(book.entries))
    first, second = plan.candidates
    wrong_reading = replace(second, hint=replace(second.hint, text="xíng"))
    apply_plan(annotated, replace(plan, candidates=(first, wrong_reading)))
    with ZipFile(updated_path, "w") as archive:
        for entry in annotated.entries.values():
            archive.writestr(entry.info, entry.data)
    assert prior_hints(book, updated_path, plan) == {first.id: "yín"}
