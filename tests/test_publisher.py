"""Regression coverage for publisher defects repaired in generated copies."""

from __future__ import annotations

# EPUB source fixture strings intentionally preserve compact publisher markup.
# ruff: noqa: E501
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import pytest
from lxml import etree

import glossleaf.publisher as publisher_module
from glossleaf.archive import Book
from glossleaf.publisher import repair_publisher_defects
from glossleaf.render import annotate_book
from glossleaf.selection import Hint, Profile, Selector

XHTML = "{http://www.w3.org/1999/xhtml}"
OPF = "{http://www.idpf.org/2007/opf}"
DC = "{http://purl.org/dc/elements/1.1/}"
NCX = "{http://www.daisy.org/z3986/2005/ncx/}"


def _book(path: Path) -> Book:
    entries = {
        "mimetype": b"application/epub+zip",
        "META-INF/container.xml": (
            b'<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            b'<rootfiles><rootfile full-path="OEBPS/book.opf" '
            b'media-type="application/oebps-package+xml"/></rootfiles></container>'
        ),
        "OEBPS/book.opf": b"""<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="book-id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="book-id">9781942788775</dc:identifier><dc:source id="source-id">source</dc:source><dc:title>Example title</dc:title><dc:language>en</dc:language><meta property="identifier-type" refines="isbn-id" scheme="onix:codelist5">15</meta><meta property="identifier-type" refines="#source-id">01</meta><meta property="identifier-type" refines="source-id">01</meta></metadata><manifest><item id="chapter" href="chapter.xhtml" media-type="application/xhtml+xml"/><item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/></manifest><spine><itemref idref="chapter"/></spine></package>""",
        "OEBPS/chapter.xhtml": b"""<html xmlns="http://www.w3.org/1999/xhtml"><head><title/></head><body><p><a href="https://example.test%20article/path with spaces">link</a></p></body></html>""",
        "OEBPS/toc.ncx": b"""<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/"><head><meta name="dtb:uid" content="wrong"/></head></ncx>""",
    }
    with ZipFile(path, "w") as archive:
        for name, data in entries.items():
            archive.writestr(
                name, data, ZIP_STORED if name == "mimetype" else ZIP_DEFLATED
            )
    return Book.read(path)


def test_repairs_verified_publisher_defects_only_in_memory(tmp_path: Path) -> None:
    path = tmp_path / "publisher.epub"
    source = _book(path)
    original = path.read_bytes()

    repair_publisher_defects(source)

    package = etree.fromstring(source.entries[source.package_path].data)
    identifier_types = package.findall(f"{OPF}metadata/{OPF}meta")
    assert [item.get("refines") for item in identifier_types] == [
        "#book-id",
        "#source-id",
        "#source-id",
    ]
    chapter = etree.fromstring(source.entries["OEBPS/chapter.xhtml"].data)
    assert chapter.findtext(f"{XHTML}head/{XHTML}title") == "Example title"
    link = chapter.find(f".//{XHTML}a")
    assert link is not None
    assert link.get("href") == "https://example.test/article/path%20with%20spaces"
    ncx = etree.fromstring(source.entries["OEBPS/toc.ncx"].data)
    ncx_identifier = ncx.find(f".//{NCX}meta")
    assert ncx_identifier is not None
    assert ncx_identifier.get("content") == "9781942788775"
    assert path.read_bytes() == original

    repaired = dict(source.entries)
    repair_publisher_defects(source)
    assert source.entries == repaired


def test_leaves_clean_and_unrepairable_metadata_unchanged(tmp_path: Path) -> None:
    source = _book(tmp_path / "publisher.epub")
    package = source.entries[source.package_path]
    source.entries[source.package_path] = type(package)(
        package.data.replace(b"9781942788775", b"9781942788776").replace(
            b'refines="source-id"', b'refines="#source-id"'
        ),
        package.info,
    )
    before = dict(source.entries)

    repair_publisher_defects(source)

    assert source.entries[source.package_path] == before[source.package_path]


def test_repairs_a_rendered_chapter_before_committing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _book(tmp_path / "publisher.epub")
    chapter = source.chapters[0]
    entry = source.entries[chapter]
    source.entries[chapter] = type(entry)(
        b"""<html xmlns="http://www.w3.org/1999/xhtml"><head><title/></head><body><p>silt</p><p><a href="https://example.test%20article/path">link</a></p></body></html>""",
        entry.info,
    )

    def choose_silt(
        _: Selector, text: str, *, inline_boundaries: tuple[int, ...] = ()
    ) -> list[Hint]:
        assert text == "silt"
        return [Hint(0, 4, "silt", "silt", "fine mud", "en")]

    monkeypatch.setattr(Selector, "choose", choose_silt)

    assert annotate_book(source, Profile()) == 1

    repaired = etree.fromstring(source.entries[chapter].data)
    assert repaired.findtext(f"{XHTML}head/{XHTML}title") == "Example title"
    link = repaired.find(f".//{XHTML}a")
    assert link is not None
    assert link.get("href") == "https://example.test/article/path"


def test_repairs_only_invalid_external_uri_components() -> None:
    assert (
        publisher_module._repair_external_uri(
            "https://example.test/path?key=value#fragment"
        )
        == "https://example.test/path?key=value#fragment"
    )
    assert (
        publisher_module._repair_external_uri(
            "http://fortune.test/path with spaces?key=value with spaces#two words"
        )
        == "http://fortune.test/path%20with%20spaces?key=value%20with%20spaces#two%20words"
    )
    assert publisher_module._repair_external_uri("mailto:reader@example.test") == (
        "mailto:reader@example.test"
    )


def test_does_not_invent_missing_identifier_or_title() -> None:
    root = etree.fromstring(
        b"""<package xmlns="http://www.idpf.org/2007/opf" unique-identifier="missing"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="other">978</dc:identifier><dc:title> </dc:title></metadata></package>"""
    )
    metadata = root.find(f"{OPF}metadata")
    assert metadata is not None

    assert publisher_module._unique_identifier(root, metadata) is None
    assert publisher_module._publication_title(metadata) is None
    assert not publisher_module._repair_identifier_type(metadata)
    assert (
        publisher_module._unique_identifier(
            etree.fromstring(b'<package xmlns="http://www.idpf.org/2007/opf"/>'),
            metadata,
        )
        is None
    )


def test_leaves_missing_or_unproven_identifier_type_refinements_untouched() -> None:
    metadata = etree.fromstring(
        b"""<metadata xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="book-id">9781942788775</dc:identifier><meta property="identifier-type">15</meta><meta property="identifier-type" refines="missing" scheme="other">15</meta></metadata>"""
    )
    identifier_types = metadata.findall(f"{OPF}meta")

    assert not publisher_module._repair_identifier_type(metadata)
    assert [item.get("refines") for item in identifier_types] == [None, "missing"]


@pytest.mark.parametrize(
    "identifiers",
    [
        '<dc:identifier id="first">9781942788775</dc:identifier>'
        '<dc:identifier id="second">9781491910955</dc:identifier>',
        '<dc:identifier id="book-id">9781942788776</dc:identifier>',
        '<dc:identifier id="book-id">not-an-isbn</dc:identifier>',
    ],
)
def test_leaves_unproven_isbn13_refinement_untouched(identifiers: str) -> None:
    metadata = etree.fromstring(
        (
            '<metadata xmlns="http://www.idpf.org/2007/opf" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/">'
            f"{identifiers}"
            '<meta property="identifier-type" refines="missing" '
            'scheme="onix:codelist5">15</meta></metadata>'
        ).encode()
    )
    identifier_type = metadata.find(f"{OPF}meta")
    assert identifier_type is not None

    assert not publisher_module._repair_identifier_type(metadata)
    assert identifier_type.get("refines") == "missing"
