from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest
from lxml import etree

from glossleaf import render
from glossleaf.archive import ArchiveEntry, Book
from glossleaf.render import DC, OPF, XHTML, XML_LANG, annotate_book
from glossleaf.selection import Hint, Placement, Profile, Selector

FIXTURE = Path(__file__).parent / "fixtures/rendering/placement.epub"


def publication(body: str) -> Book:
    book = Book.read(FIXTURE)
    path = book.chapters[0]
    data = f'<html xmlns="{XHTML[1:-1]}">{body}</html>'.encode()
    book.entries[path] = replace(book.entries[path], data=data)
    return replace(book, chapters=(path,))


def all_silt(
    self: Selector, text: str, *, inline_boundaries: Sequence[int] = ()
) -> list[Hint]:
    import re

    return [
        Hint(
            start=m.start(),
            end=m.end(),
            word="silt",
            lemma="silt",
            text="fine mud",
            language="en",
        )
        for m in re.finditer(r"\bsilt\b", text)
    ]


def rendered_words(paragraph: etree._Element, placement: Placement) -> list[str]:
    """Return the annotated source words, independently of the hint placement."""
    if placement == "above":
        return [node.text or "" for node in paragraph.findall(f"{XHTML}ruby")]
    words = []
    for node in paragraph.findall(f"{XHTML}span"):
        previous = node.getprevious()
        preceding = paragraph.text if previous is None else previous.tail
        assert preceding
        words.append(preceding.split()[-1])
    return words


@pytest.mark.parametrize("placement", ["above", "beside"])
def test_positions_preservation_and_languages(
    placement: Placement, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Selector, "choose", all_silt)
    body = (
        '<body xmlns:epub="http://www.idpf.org/2007/ops"><h2>silt</h2>'
        "<p>silt, silt:<em>silt</em> silt.</p><a>silt</a><ruby>silt<rt>mud</rt></ruby>"
        '<div epub:type="footnote">silt</div><p role="doc-endnote">silt</p>'
        '<p lang="fr">silt</p><p hidden="">silt</p><aside>silt</aside>'
        '<p class="glossleaf-hint">silt</p><svg xmlns="http://www.w3.org/2000/svg"/>'
        "<p>si<em>lt</em></p><!-- silt --></body>"
    )
    book = publication(body)
    chapter = book.chapters[0]
    originals = dict(book.entries)
    assert annotate_book(book, Profile(placement=placement)) == 4
    root = etree.fromstring(book.entries[chapter].data)
    para = root.find(f".//{XHTML}p")
    assert para is not None
    tag = "rt" if placement == "above" else "span"
    hints = para.findall(f".//{XHTML}{tag}")
    assert len(hints) == 4
    assert all(node.get("lang") == node.get(XML_LANG) == "en" for node in hints)
    text = "".join(para.itertext())
    marked = "siltfine mud" if placement == "above" else "silt (fine mud)"
    assert text == f"{marked}, {marked}:{marked} {marked}."
    for path, entry in originals.items():
        if path not in (chapter, book.package_path):
            assert book.entries[path] == entry
    package = etree.fromstring(book.entries[book.package_path].data)
    assert (
        package.findtext(f"{OPF}metadata/{DC}contributor")
        == "Glossleaf annotation engine"
    )


@pytest.mark.parametrize("body", ["<body/>", '<body lang="fr"><p>silt</p></body>'])
def test_unchanged_book(body: str) -> None:
    book = publication(body)
    before = dict(book.entries)
    assert annotate_book(book, Profile()) == 0
    assert book.entries == before


def test_missing_body() -> None:
    with pytest.raises(ValueError, match="body"):
        annotate_book(publication("<head/>"), Profile())


def test_preserves_annotated_epub2_identifiers_and_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(Selector, "choose", all_silt)
    book = publication("<body><p>silt.</p></body>")
    package = book.entries[book.package_path]
    source = etree.fromstring(package.data)
    identifier = source.findtext(f"{OPF}metadata/{DC}identifier")
    unique_identifier = source.get("unique-identifier")
    book.entries[book.package_path] = replace(
        package,
        data=package.data.replace(b'version="3.0"', b'version="2.0"'),
    )

    assert annotate_book(book, Profile(placement="above")) == 1

    output_package = etree.fromstring(book.entries[book.package_path].data)
    chapter = etree.fromstring(book.entries[book.chapters[0]].data)
    assert output_package.get("version") == "3.0"
    assert output_package.get("unique-identifier") == unique_identifier
    assert output_package.findtext(f"{OPF}metadata/{DC}identifier") == identifier
    assert chapter.find(f".//{XHTML}ruby") is not None


@pytest.mark.parametrize("placement", ["above", "beside"])
def test_epub2_hints_keep_text_and_language(
    placement: Placement, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Selector, "choose", all_silt)
    book = publication("<body><p>silt.</p></body>")
    package = book.entries[book.package_path]
    book.entries[book.package_path] = replace(
        package,
        data=package.data.replace(b'version="3.0"', b'version="2.0"'),
    )

    assert annotate_book(book, Profile(placement=placement)) == 1

    chapter = etree.fromstring(book.entries[book.chapters[0]].data)
    if placement == "above":
        ruby = chapter.find(f".//{XHTML}ruby")
        assert ruby is not None
        assert ruby.text == "silt"
        hint = ruby.find(XHTML + "rt")
        assert hint is not None
        assert hint.text == "fine mud"
    else:
        hint = chapter.find(f".//{XHTML}span[@class='glossleaf-hint']")
        assert hint is not None
        assert hint.text == " (fine mud)"
    assert hint.get("lang") == hint.get(XML_LANG) == "en"


def test_epub2_repairs_only_legacy_validation_defects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(Selector, "choose", all_silt)
    book = publication(
        '<body><p data-AmznRemoved="1"><a href="kindle:legacy">legacy</a></p>'
        "<p>silt.</p></body>"
    )
    chapter = book.chapters[0]
    book.entries[chapter] = replace(
        book.entries[chapter],
        data=book.entries[chapter].data.replace(b"<html", b'<html class="legacy"'),
    )
    package = book.entries[book.package_path]
    book.entries[book.package_path] = replace(
        package,
        data=package.data.replace(b'version="3.0"', b'version="2.0"').replace(
            b"</manifest>",
            b'<item id="fallback" href="styles/fallback.css" '
            b'media-type="text/css"/></manifest>',
        ),
    )
    book.entries["styles/fallback.css"] = replace(
        package,
        data=(
            b".missing { background: #fff url(missing.png) no-repeat; }"
            b".kept { background-image: url(images/kept.png#icon); }"
        ),
    )
    book.entries["styles/images/kept.png"] = replace(package, data=b"image")

    assert annotate_book(book, Profile()) == 1

    repaired = etree.fromstring(book.entries[chapter].data)
    legacy = repaired.find(f".//{XHTML}p")
    assert legacy is not None
    assert legacy.get("data-AmznRemoved") is None
    link = legacy.find(XHTML + "a")
    assert link is not None
    assert link.get("href") == "kindle:legacy"
    assert "legacy" in "".join(repaired.itertext())
    stylesheet = book.entries["styles/fallback.css"].data
    assert b"background: #fff none no-repeat" in stylesheet
    assert b"url(images/kept.png#icon)" in stylesheet


@pytest.mark.parametrize("url", ["https://example.test/image.png", "#section"])
def test_legacy_css_repair_preserves_external_and_fragment_urls(url: str) -> None:
    book = publication("<body><p>silt.</p></body>")
    match = render.CSS_URL.search(f"url({url})")
    assert match is not None

    assert render._replace_missing_css_url(
        match, "styles/book.css", book
    ) == match.group(0)


@pytest.mark.parametrize("value", ["kindle:embed:unknown", "kindle:embed:9999"])
def test_unproven_kindle_embed_is_preserved(value: str) -> None:
    book = publication("<body><p>silt.</p></body>")

    assert render._resolve_kindle_embed(value, book.chapters[0], book, {}) is None


def test_legacy_repair_leaves_non_utf8_declared_css_unchanged() -> None:
    book = publication("<body><p>silt.</p></body>")
    package = book.entries[book.package_path]
    book.entries[book.package_path] = replace(
        package,
        data=package.data.replace(
            b"</manifest>",
            b'<item id="binary-css" href="styles/binary.css" media-type="text/css"/>'
            b'<item id="missing" href="text/missing.xhtml" '
            b'media-type="application/xhtml+xml"/>'
            b"</manifest>",
        ),
    )
    book.entries["styles/binary.css"] = replace(package, data=b"\xff")
    changed: dict[str, ArchiveEntry] = {}

    render._repair_legacy_compatibility(book, changed)

    assert "styles/binary.css" not in changed


def test_resolves_kindle_embed_only_through_a_unique_image_only_spine_page() -> None:
    book = publication("<body><p>silt.</p></body>")
    template = book.entries[book.chapters[0]]
    source = "text/source.xhtml"
    title = "titlepage.xhtml"
    image = "images/00002.jpeg"
    book.entries[source] = replace(
        template,
        data=(
            b'<html xmlns="http://www.w3.org/1999/xhtml"><body><!-- note -->'
            b'<a href="kindle:embed:0002">cover</a></body></html>'
        ),
    )
    book.entries[title] = replace(
        template,
        data=(
            b'<html xmlns="http://www.w3.org/1999/xhtml" '
            b'xmlns:xlink="http://www.w3.org/1999/xlink"><body>'
            b'<svg xmlns="http://www.w3.org/2000/svg">'
            b'<image xlink:href="images/00002.jpeg"/></svg></body></html>'
        ),
    )
    book.entries[image] = replace(template, data=b"image")
    package = book.entries[book.package_path]
    book.entries[book.package_path] = replace(
        package,
        data=package.data.replace(
            b"</manifest>",
            b'<item id="source" href="text/source.xhtml" '
            b'media-type="application/xhtml+xml"/>'
            b'<item id="title" href="titlepage.xhtml" '
            b'media-type="application/xhtml+xml"/>'
            b'<item id="cover" href="images/00002.jpeg" media-type="image/jpeg"/>'
            b"</manifest>",
        ),
    )
    book = replace(book, chapters=(source, title))

    assert (
        render._resolve_kindle_embed("kindle:embed:0002", source, book, {})
        == "../titlepage.xhtml"
    )
    changed: dict[str, ArchiveEntry] = {}
    render._repair_legacy_compatibility(book, changed)
    source_root = etree.fromstring(changed[source].data)
    link = source_root.find(f".//{XHTML}a")
    assert link is not None
    assert link.get("href") == "../titlepage.xhtml"
    book.entries[title] = replace(
        template,
        data=(
            b'<html xmlns="http://www.w3.org/1999/xhtml"><body>'
            b'<a href="images/00002.jpeg"/></body></html>'
        ),
    )
    assert render._resolve_kindle_embed("kindle:embed:0002", source, book, {}) is None


def test_missing_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    book = publication("<body><p>silt</p></body>")
    monkeypatch.setattr(Selector, "choose", all_silt)
    book.entries[book.package_path] = replace(
        book.entries[book.package_path], data=b"<package/>"
    )
    with pytest.raises(ValueError, match="metadata"):
        annotate_book(book, Profile())


def test_plan_binds_source_and_reuses_selection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from glossleaf.render import apply_plan, plan_book

    monkeypatch.setattr(Selector, "choose", all_silt)
    book = publication("<body><p>silt.</p></body>")
    plan = plan_book(book, Profile())
    assert plan.candidates[0].id == f"{book.chapters[0]}#0:0-4"
    assert plan_book(book, Profile()) == plan
    apply_plan(book, plan)
    with pytest.raises(ValueError, match="changed since selection"):
        apply_plan(book, plan)


def test_corrupt_render_discards_changes(monkeypatch: pytest.MonkeyPatch) -> None:
    from glossleaf import render

    def broken_writer(
        slot: render.TextSlot, hints: list[Hint], profile: Profile
    ) -> list[etree._Element]:
        slot.element.text = "changed"
        return []

    monkeypatch.setattr(Selector, "choose", all_silt)
    monkeypatch.setattr(render, "_apply", broken_writer)
    book = publication("<body><p>silt</p></body>")
    before = dict(book.entries)
    with pytest.raises(ValueError, match="changed the source text"):
        annotate_book(book, Profile())
    assert book.entries == before


@pytest.mark.parametrize("placement", ["above", "beside"])
def test_split_word_does_not_consume_sparse_hint_capacity(placement: Placement) -> None:
    """A word that crosses markup must leave capacity for a placeable hint."""
    book = publication(
        "<body><p>An ed<em>dy</em> spun in the water. "
        "Brown silt settled in the river.</p></body>"
    )
    chapter = book.chapters[0]

    assert annotate_book(book, Profile(placement=placement)) == 1

    root = etree.fromstring(book.entries[chapter].data)
    paragraph = root.find(f".//{XHTML}p")
    assert paragraph is not None
    assert paragraph.text == "An ed"
    emphasis = paragraph.find(f"{XHTML}em")
    assert emphasis is not None
    assert emphasis.text == "dy"
    assert rendered_words(paragraph, placement) == ["silt"]


@pytest.mark.parametrize("placement", ["above", "beside"])
def test_split_word_does_not_suppress_a_later_matching_word(
    placement: Placement,
) -> None:
    """An unplaceable match cannot start the repeat-suppression window."""
    book = publication(
        "<body><p>An ed<em>dy</em> spun in the water. "
        + "ordinary " * 40
        + "Another eddy spun in the river.</p></body>"
    )
    chapter = book.chapters[0]

    assert annotate_book(book, Profile(density="dense", placement=placement)) == 1

    root = etree.fromstring(book.entries[chapter].data)
    paragraph = root.find(f".//{XHTML}p")
    assert paragraph is not None
    assert paragraph.text == "An ed"
    emphasis = paragraph.find(f"{XHTML}em")
    assert emphasis is not None
    assert emphasis.text == "dy"
    assert rendered_words(paragraph, placement) == ["eddy"]


@pytest.mark.parametrize("placement", ["above", "beside"])
def test_hint_can_touch_inline_boundaries_when_its_context_crosses_markup(
    placement: Placement,
) -> None:
    """Only a word that crosses a boundary is ineligible for a hint."""
    book = publication(
        "<body><p>An <em>ordinary </em>eddy<em> </em>sp<em>un</em>.</p></body>"
    )
    chapter = book.chapters[0]

    assert annotate_book(book, Profile(density="dense", placement=placement)) == 1

    root = etree.fromstring(book.entries[chapter].data)
    paragraph = root.find(f".//{XHTML}p")
    assert paragraph is not None
    assert rendered_words(paragraph, placement) == ["eddy"]


@pytest.mark.parametrize("placement", ["above", "beside"])
def test_levelled_profile_renders_a_phrase_over_its_constituent_word(
    placement: Placement,
) -> None:
    book = publication(
        "<body><p>She drew a blank when the question asked for the name.</p></body>"
    )
    profile = Profile(
        schema_version=2, reading_level="B1", density="dense", placement=placement
    )
    chapter = book.chapters[0]

    assert annotate_book(book, profile) == 1

    root = etree.fromstring(book.entries[chapter].data)
    paragraph = root.find(f".//{XHTML}p")
    assert paragraph is not None
    if placement == "above":
        assert rendered_words(paragraph, placement) == ["drew a blank"]
    else:
        assert paragraph.text == "She drew a blank"


def test_an_unresolved_provider_candidate_cannot_be_written() -> None:
    from glossleaf.render import apply_plan, plan_book
    from glossleaf.selection import AdvancedSettings

    book = publication("<body><p>a constraint</p></body>")
    profile = Profile(
        schema_version=3,
        reading_level="B1",
        hint_type="translate",
        language="fr",
        advanced=AdvancedSettings(enabled=True),
    )
    plan = plan_book(book, profile)
    assert plan.candidates and not plan.candidates[0].hint.text
    original = dict(book.entries)
    with pytest.raises(ValueError, match="Resolve advanced"):
        apply_plan(book, plan)
    assert book.entries == original
