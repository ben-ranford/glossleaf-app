"""Exercise EPUB 2 metadata and navigation conversion independently of rendering."""

from dataclasses import replace
from pathlib import Path
from zipfile import ZipInfo

import pytest
from lxml import etree

from glossleaf.archive import OPF_NS, ArchiveEntry, Book, EPUBError
from glossleaf.epub2_package import promote_package

OPF = f"{{{OPF_NS}}}"
NCX = "http://www.daisy.org/z3986/2005/ncx/"
XHTML = "http://www.w3.org/1999/xhtml"
EPUB = "http://www.idpf.org/2007/ops"
PACKAGE = f"""<package xmlns="{OPF_NS}" xmlns:o="{OPF_NS}" version="2.0"
 unique-identifier="isbn"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
 <dc:identifier id="isbn" o:scheme="ISBN">123</dc:identifier>
 <dc:creator o:file-as="Author, A" o:role="aut">A Author</dc:creator></metadata>
 <manifest><item id="chapter" href="text/ch.xhtml" media-type="application/xhtml+xml"/>
 <item id="ncx" href="nav/toc.ncx" media-type="application/x-dtbncx+xml"/>
 </manifest><spine toc="ncx"><itemref idref="chapter"/></spine></package>""".encode()
CHAPTER = f'<html xmlns="{XHTML}"><body><p id="one">Words</p></body></html>'.encode()
NCX_DATA = f"""<?xml version="1.0"?>
<!DOCTYPE ncx PUBLIC "-//NISO//DTD ncx 2005-1//EN" "http://www.daisy.org/z3986/2005/ncx-2005-1.dtd">
<ncx xmlns="{NCX}"><navMap><navPoint><navLabel><text>Start</text></navLabel>
<content src="../text/ch.xhtml"/><navPoint><navLabel><text>Detail</text></navLabel>
<content src="../text/ch.xhtml#one"/></navPoint></navPoint></navMap>
<pageList><pageTarget><navLabel><text>1</text></navLabel>
<content src="../text/ch.xhtml#one"/></pageTarget></pageList></ncx>""".encode()


def source() -> Book:
    resources = {
        "book.opf": PACKAGE,
        "nav/toc.ncx": NCX_DATA,
        "text/ch.xhtml": CHAPTER,
        "nav/glossleaf-navigation.xhtml": CHAPTER,
    }
    return Book(
        Path("original.epub"),
        {path: ArchiveEntry(data, ZipInfo(path)) for path, data in resources.items()},
        ("text/ch.xhtml",),
        "book.opf",
    )


def test_generated_nav_preserves_labels_order_links_and_source_ids() -> None:
    book = source()
    root = etree.fromstring(PACKAGE)
    changed: dict[str, ArchiveEntry] = {}
    manifest = root.find(OPF + "manifest")
    assert manifest is not None
    font = etree.SubElement(
        manifest,
        OPF + "item",
        id="font",
        href="font.ttf",
        attrib={"media-type": "application/x-font-truetype"},
    )
    book.entries["font.ttf"] = ArchiveEntry(b"font bytes", ZipInfo("font.ttf"))
    promote_package(root, book, changed)
    assert font.get("media-type") == "font/ttf"
    assert "font.ttf" not in changed
    assert root.get("version") == "3.0"
    assert root.get("unique-identifier") == "isbn"
    assert root.findtext(f"{OPF}metadata/{{*}}identifier") == "123"
    assert root.findtext(f".//{OPF}meta[@property='identifier-type']") == "ISBN"
    assert root.findtext(f".//{OPF}meta[@property='file-as']") == "Author, A"
    assert root.findtext(f".//{OPF}meta[@property='role']") == "aut"
    assert (
        root.findtext(f".//{OPF}meta[@property='dcterms:modified']")
        == "1980-01-01T00:00:00Z"
    )
    nav_item = root.find(f".//{OPF}item[@properties='nav']")
    assert nav_item is not None
    assert nav_item.get("href") == "nav/glossleaf-navigation-2.xhtml"
    nav = etree.fromstring(changed["nav/glossleaf-navigation-2.xhtml"].data)
    assert nav.xpath("//*[local-name()='a']/@href") == [
        "../text/ch.xhtml",
        "../text/ch.xhtml#one",
        "../text/ch.xhtml#one",
    ]
    assert nav.xpath("//*[local-name()='a']/text()") == ["Start", "Detail", "1"]
    assert b"DOCTYPE" not in changed["nav/toc.ncx"].data
    assert book.entries["nav/toc.ncx"].data == NCX_DATA


def test_existing_navigation_and_svg_receive_properties() -> None:
    book = source()
    root = etree.fromstring(PACKAGE)
    chapter = book.entries["text/ch.xhtml"]
    changed = {
        "text/ch.xhtml": replace(
            chapter,
            data=f"""<html xmlns="{XHTML}" xmlns:e="{EPUB}"><body>
    <nav e:type="landmarks"/><nav e:type="toc"/><svg xmlns="http://www.w3.org/2000/svg"/></body></html>""".encode(),
        )
    }
    promote_package(root, book, changed)
    item = root.find(f".//{OPF}item[@id='chapter']")
    assert item is not None and item.get("properties") == "nav svg"
    assert not any("glossleaf-navigation" in key for key in changed)


@pytest.mark.parametrize(
    ("part", "replacement", "error"),
    [
        (b"<navMap>", b"<navMapBad>", "no navigation points"),
        (b'<content src="../text/ch.xhtml"/>', b"<content/>", "lacks a label"),
    ],
)
def test_invalid_ncx_fails_clearly(part: bytes, replacement: bytes, error: str) -> None:
    book = source()
    entry = book.entries["nav/toc.ncx"]
    data = NCX_DATA.replace(part, replacement)
    if replacement == b"<navMapBad>":
        data = data.replace(b"</navMap>", b"</navMapBad>")
    book.entries["nav/toc.ncx"] = replace(entry, data=data)
    with pytest.raises(EPUBError, match=error):
        promote_package(etree.fromstring(PACKAGE), book, {})


@pytest.mark.parametrize(
    ("remove", "message"),
    [
        ("metadata", "Missing package metadata"),
        ("manifest", "Missing EPUB 2"),
        ("item", "table of contents"),
    ],
)
def test_missing_required_structure(remove: str, message: str) -> None:
    root = etree.fromstring(PACKAGE)
    target = root.find(f".//{OPF}item[@id='ncx']" if remove == "item" else OPF + remove)
    assert target is not None
    parent = target.getparent()
    assert parent is not None
    parent.remove(target)
    with pytest.raises(EPUBError, match=message):
        promote_package(root, source(), {})


@pytest.mark.parametrize("failure", ["media-type", "href", "file"])
def test_invalid_manifest_resource(failure: str) -> None:
    root = etree.fromstring(PACKAGE)
    chapter = root.find(f".//{OPF}item[@id='chapter']")
    assert chapter is not None
    if failure == "file":
        chapter.set("href", "absent.xhtml")
    else:
        del chapter.attrib[failure]
    with pytest.raises(EPUBError, match="EPUB 2 manifest"):
        promote_package(root, source(), {})


def test_navigation_without_a_page_list_has_only_a_toc() -> None:
    book = source()
    ncx_path = "nav/toc.ncx"
    ncx = etree.fromstring(NCX_DATA)
    pages = ncx.find(f"{{{NCX}}}pageList")
    assert pages is not None
    ncx.remove(pages)
    book.entries[ncx_path] = replace(book.entries[ncx_path], data=etree.tostring(ncx))
    changed: dict[str, ArchiveEntry] = {}
    promote_package(etree.fromstring(PACKAGE), book, changed)
    document = etree.fromstring(changed["nav/glossleaf-navigation-2.xhtml"].data)
    assert [nav.get(f"{{{EPUB}}}type") for nav in document.iter(f"{{{XHTML}}}nav")] == [
        "toc"
    ]
