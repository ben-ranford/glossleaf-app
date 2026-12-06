"""Check exact reuse of annotations from a prior, validated EPUB."""

from dataclasses import replace
from pathlib import Path
from zipfile import ZipFile, ZipInfo

import pytest
from lxml import etree
from test_render import FIXTURE

from glossleaf.archive import ArchiveEntry, Book, EPUBError
from glossleaf.cli import publish
from glossleaf.render import SOURCE_LENGTH, XHTML, AnnotationPlan, apply_plan, plan_book
from glossleaf.reprocess import _annotation, prior_hints
from glossleaf.selection import AdvancedSettings, Placement, Profile

LANGUAGE = "zh-Hans"
TEXT = (
    "<body><p>The <em>aggrieved</em> worker looked forlorn. "
    "The clerk gave an unequivocal answer.</p>"
    '<p>A <ruby>flower<rt xml:lang="zh-Hans" lang="zh-Hans">花</rt></ruby> grew.</p>'
    "<!-- Original note. -->"
    "</body>"
)
GLOSSES = {"aggrieved": "愤愤不平的", "forlorn": "孤苦的", "unequivocal": "明确的"}


def original(tmp_path: Path, *, epub2: bool = False) -> Book:
    with ZipFile(FIXTURE) as fixture:
        spine = Book.read(FIXTURE)
        path = tmp_path / "original.epub"
        with ZipFile(path, "w") as archive:
            for entry in fixture.infolist():
                data = fixture.read(entry)
                if entry.filename == spine.chapters[0]:
                    data = (
                        f'<html xmlns="{XHTML[1:-1]}"><head><title>Example</title>'
                        f"</head>{TEXT}</html>"
                    ).encode()
                if epub2 and entry.filename == spine.package_path:
                    data = data.replace(b'version="3.0"', b'version="2.0"')
                archive.writestr(entry, data)
    return Book.read(path)


def plan_for(book: Book, placement: Placement = "above") -> AnnotationPlan:
    return plan_book(
        book,
        Profile(
            schema_version=3,
            reading_level="B2",
            hint_type="translate",
            language=LANGUAGE,
            placement=placement,
            advanced=AdvancedSettings(enabled=True, provider="lmstudio"),
        ),
    )


def previous_book(book: Book, plan: AnnotationPlan) -> Book:
    resolved = tuple(
        replace(item, hint=replace(item.hint, text=GLOSSES[item.hint.word]))
        for item in plan.candidates
        if item.hint.word in GLOSSES
    )
    assert len(resolved) == len(GLOSSES)
    previous = replace(book, entries=dict(book.entries))
    apply_plan(previous, replace(plan, candidates=resolved))
    return previous


def rewrite_spine(book: Book, edit: dict[bytes, bytes]) -> None:
    name = book.chapters[0]
    data = book.entries[name].data
    for old, new in edit.items():
        assert old in data
        data = data.replace(old, new)
    book.entries[name] = replace(book.entries[name], data=data)


def write_unchecked(book: Book, path: Path) -> None:
    with ZipFile(path, "w") as archive:
        for entry in book.entries.values():
            archive.writestr(entry.info, entry.data)


@pytest.mark.parametrize("epub2", [False, True])
@pytest.mark.parametrize("placement", ["above", "beside"])
def test_recovers_hints_verified_by_epubcheck(
    tmp_path: Path, epub2: bool, placement: Placement
) -> None:
    book = original(tmp_path, epub2=epub2)
    plan = plan_for(book, placement)
    before = book.path.read_bytes()
    previous_path = tmp_path / "annotated.epub"
    previous = previous_book(book, plan)
    publish(previous, previous_path, overwrite=False)
    if placement == "beside":
        root = etree.fromstring(previous.entries[book.chapters[0]].data)
        assert sorted(
            int(node.attrib[SOURCE_LENGTH])
            for node in root.findall(f".//{XHTML}span[@class='glossleaf-hint']")
        ) == sorted(map(len, GLOSSES))

    expected = {
        item.id: GLOSSES[item.hint.word]
        for item in plan.candidates
        if item.hint.word in GLOSSES
    }
    assert prior_hints(book, previous_path, plan) == expected
    assert book.path.read_bytes() == before
    assert Book.read(previous_path, annotated=True).chapters == book.chapters
    with pytest.raises(EPUBError, match="already annotated"):
        Book.read(previous_path)
    with pytest.raises(EPUBError, match="annotated by Glossleaf"):
        Book.read(book.path, annotated=True)


def test_does_not_guess_the_start_of_legacy_beside_hints(tmp_path: Path) -> None:
    book = original(tmp_path)
    plan = plan_for(book, "beside")
    previous = previous_book(book, plan)
    root = etree.fromstring(previous.entries[book.chapters[0]].data)
    for node in root.findall(f".//{XHTML}span[@class='glossleaf-hint']"):
        del node.attrib[SOURCE_LENGTH]
    name = book.chapters[0]
    previous.entries[name] = replace(previous.entries[name], data=etree.tostring(root))
    path = tmp_path / "legacy-beside.epub"
    publish(previous, path, overwrite=False)

    assert prior_hints(book, path, plan) == {}


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        ({b"worker": b"manager"}, "differs from the original source"),
        (
            {b"<em>": b"<strong>", b"</em>": b"</strong>"},
            "differs from the original source",
        ),
        ({"花".encode(): "草".encode()}, "changed an original hint"),
    ],
)
def test_rejects_changes_to_source_text_markup_or_native_ruby(
    tmp_path: Path, edit: dict[bytes, bytes], message: str
) -> None:
    book = original(tmp_path)
    plan = plan_for(book)
    previous = previous_book(book, plan)
    rewrite_spine(previous, edit)
    path = tmp_path / "different.epub"
    publish(previous, path, overwrite=False)

    with pytest.raises(ValueError, match=message):
        prior_hints(book, path, plan)


def test_checks_plan_and_accepts_a_cleared_edition(tmp_path: Path) -> None:
    book = original(tmp_path)
    plan = plan_for(book)
    cleared = replace(book, entries=dict(book.entries))
    apply_plan(cleared, replace(plan, candidates=()), allow_empty=True)
    path = tmp_path / "cleared.epub"
    publish(cleared, path, overwrite=False)

    assert prior_hints(book, path, plan) == {}
    assert prior_hints(book, path, replace(plan, candidates=())) == {}
    with pytest.raises(ValueError, match="Book changed since selection"):
        prior_hints(book, path, replace(plan, revision="old"))
    bad = replace(plan.candidates[0], slot_index=999)
    with pytest.raises(ValueError, match="invalid source position"):
        prior_hints(book, path, replace(plan, candidates=(bad,)))
    bad = replace(plan.candidates[0], chapter="missing.xhtml")
    with pytest.raises(ValueError, match="outside the original spine"):
        prior_hints(book, path, replace(plan, candidates=(bad,)))
    bad = replace(plan.candidates[0], hint=replace(plan.candidates[0].hint, word="an"))
    with pytest.raises(ValueError, match="plan does not match the source text"):
        prior_hints(book, path, replace(plan, candidates=(bad,)))


@pytest.mark.parametrize(
    "markup",
    [
        "<ruby>word<span>hint</span></ruby>",
        '<ruby>word<rt lang="en" xml:lang="en"><em>hint</em></rt></ruby>',
        '<ruby>word<rt lang="en">hint</rt></ruby>',
        '<ruby>word<rt lang="en" xml:lang="en" class="reader">hint</rt></ruby>',
        '<span class="glossleaf-hint" lang="en" xml:lang="en">hint</span>',
        (
            '<span class="glossleaf-hint" lang="en" xml:lang="en" '
            'data-glossleaf-source-length="999"> (hint)</span>'
        ),
    ],
)
def test_recognizes_only_expected_annotation_markup(markup: str) -> None:
    doc = etree.fromstring(f'<p xmlns="{XHTML[1:-1]}">{markup}</p>')
    assert _annotation(doc[0], 10) is None


def test_recognizes_right_to_left_glosses() -> None:
    root = etree.fromstring(
        f'<ruby xmlns="{XHTML[1:-1]}">word'
        '<rt lang="ar" xml:lang="ar" dir="rtl">كلمة</rt></ruby>'
    )
    found = _annotation(root, 10)
    assert found is not None
    hint, _base = found
    assert (hint.language, hint.gloss, hint.start, hint.end) == ("ar", "كلمة", 10, 14)


@pytest.mark.parametrize("changed", ["language", "script"])
def test_reuses_only_valid_glosses_in_the_requested_language(
    tmp_path: Path, changed: str
) -> None:
    book = original(tmp_path)
    plan = plan_for(book)
    previous = previous_book(book, plan)
    root = etree.fromstring(previous.entries[book.chapters[0]].data)
    for annotation in root.findall(f".//{XHTML}ruby/{XHTML}rt")[:3]:
        if changed == "language":
            annotation.attrib["lang"] = annotation.attrib[
                "{http://www.w3.org/XML/1998/namespace}lang"
            ] = "ja"
        else:
            annotation.text = "Latin"
    chapter = book.chapters[0]
    previous.entries[chapter] = replace(
        previous.entries[chapter], data=etree.tostring(root)
    )
    path = tmp_path / "language.epub"
    write_unchecked(previous, path)

    assert prior_hints(book, path, plan) == {}


def test_rejects_a_different_publication_or_resource(tmp_path: Path) -> None:
    book = original(tmp_path)
    plan = plan_for(book)
    previous = previous_book(book, plan)
    path = tmp_path / "unrelated.epub"
    name = "other.txt"
    previous.entries[name] = ArchiveEntry(b"unrelated content", ZipInfo(name))
    write_unchecked(previous, path)
    with pytest.raises(ValueError, match="does not match the original EPUB"):
        prior_hints(book, path, plan)
    del previous.entries[name]
    name = previous.package_path
    entry = previous.entries[name]
    previous.entries[name] = replace(
        entry, data=entry.data.replace(b"</metadata>", b"<!-- edited --></metadata>")
    )
    assert previous.entries[name] != entry
    write_unchecked(previous, path)
    with pytest.raises(ValueError, match="differ in the original resource"):
        prior_hints(book, path, plan)
