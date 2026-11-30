"""Preserve EPUB 2 metadata and navigation when publishing semantic ruby in EPUB 3."""

from __future__ import annotations

import posixpath
import re
from dataclasses import replace
from datetime import UTC, datetime
from itertools import count
from urllib.parse import quote
from zipfile import ZIP_DEFLATED, ZipInfo

from lxml import etree

from glossleaf.archive import (
    OPF_NS,
    XHTML_MEDIA_TYPE,
    ArchiveEntry,
    Book,
    EPUBError,
    _resolve_href,
    parse_xhtml,
    parse_xml,
)

_OPF = f"{{{OPF_NS}}}"
_XHTML = "http://www.w3.org/1999/xhtml"
_EPUB = "http://www.idpf.org/2007/ops"
_NCX = "{http://www.daisy.org/z3986/2005/ncx/}"
_NCX_MEDIA = "application/x-dtbncx+xml"
_FONT_TYPES = {
    "application/x-font-truetype": "font/ttf",
    "application/x-font-opentype": "font/otf",
    "application/vnd.ms-opentype": "font/otf",
    "application/font-woff": "font/woff",
}
_NCX_DOCTYPE = re.compile(
    rb"""^(\s*(?:<\?xml[^?]*\?>\s*)?)<!DOCTYPE\s+ncx\s+PUBLIC\s+"""
    rb"""["']-//NISO//DTD ncx 2005-1//EN["']\s+"""
    rb"""["']https?://www\.daisy\.org/z3986/2005/ncx-2005-1\.dtd["']\s*>"""
)


def _free_id(used: set[str], prefix: str) -> str:
    identifier = prefix
    suffixes = count(2)
    while identifier in used:
        identifier = f"{prefix}-{next(suffixes)}"
    used.add(identifier)
    return identifier


def _metadata(root: etree._Element, used: set[str], book: Book) -> None:
    metadata = root.find(_OPF + "metadata")
    if metadata is None:
        raise EPUBError("Missing package metadata")
    for element in list(metadata):
        for old, prop in (
            ("file-as", "file-as"),
            ("role", "role"),
            ("scheme", "identifier-type"),
        ):
            value = element.attrib.pop(_OPF + old, None)
            if value is not None:
                identifier = element.get("id") or _free_id(used, "glossleaf-metadata")
                element.set("id", identifier)
                meta = etree.SubElement(
                    metadata, _OPF + "meta", refines="#" + identifier, property=prop
                )
                meta.text = value
    if metadata.find(_OPF + "meta[@property='dcterms:modified']") is None:
        # Use a stable source timestamp for reproducible conversion.
        stamp = datetime(*book.entries[book.package_path].info.date_time, tzinfo=UTC)
        etree.SubElement(metadata, _OPF + "meta", property="dcterms:modified").text = (
            stamp.strftime("%Y-%m-%dT%H:%M:%SZ")
        )


def _navigation_list(parent: etree._Element, points: list[etree._Element]) -> None:
    listing = etree.SubElement(parent, f"{{{_XHTML}}}ol")
    for point in points:
        target = point.find(_NCX + "content")
        label = point.findtext(_NCX + "navLabel/" + _NCX + "text")
        if target is None or not target.get("src") or not label:
            raise EPUBError("EPUB 2 navigation point lacks a label or destination")
        item = etree.SubElement(listing, f"{{{_XHTML}}}li")
        etree.SubElement(item, f"{{{_XHTML}}}a", href=target.attrib["src"]).text = label
        children = point.findall(_NCX + "navPoint")
        if children:
            _navigation_list(item, children)


def _add_navigation(
    book: Book,
    changed: dict[str, ArchiveEntry],
    manifest: etree._Element,
    ncx_path: str,
    ncx: etree._Element,
    used: set[str],
) -> None:
    points = ncx.findall(_NCX + "navMap/" + _NCX + "navPoint")
    if not points:
        raise EPUBError("EPUB 2 table of contents has no navigation points")
    html = etree.Element(f"{{{_XHTML}}}html", nsmap={None: _XHTML, "epub": _EPUB})
    head = etree.SubElement(html, f"{{{_XHTML}}}head")
    etree.SubElement(head, f"{{{_XHTML}}}title").text = "Contents"
    body = etree.SubElement(html, f"{{{_XHTML}}}body")
    nav = etree.SubElement(body, f"{{{_XHTML}}}nav", {f"{{{_EPUB}}}type": "toc"})
    _navigation_list(nav, points)
    pages = ncx.findall(_NCX + "pageList/" + _NCX + "pageTarget")
    if pages:
        page_nav = etree.SubElement(
            body, f"{{{_XHTML}}}nav", {f"{{{_EPUB}}}type": "page-list"}
        )
        _navigation_list(page_nav, pages)
    # Write beside the NCX so each original relative link keeps its base URI.
    identifier = _free_id(used, "glossleaf-navigation")
    path = posixpath.join(posixpath.dirname(ncx_path), identifier + ".xhtml")
    while path in book.entries:
        identifier = _free_id(used, "glossleaf-navigation")
        path = posixpath.join(posixpath.dirname(ncx_path), identifier + ".xhtml")
    info = ZipInfo(path, book.entries[ncx_path].info.date_time)
    info.compress_type = ZIP_DEFLATED
    changed[path] = ArchiveEntry(
        etree.tostring(html, encoding="utf-8", xml_declaration=True), info
    )
    href = quote(posixpath.relpath(path, posixpath.dirname(book.package_path) or "."))
    etree.SubElement(
        manifest,
        _OPF + "item",
        id=identifier,
        href=href,
        attrib={"media-type": XHTML_MEDIA_TYPE, "properties": "nav"},
    )


def promote_package(
    root: etree._Element, book: Book, changed: dict[str, ArchiveEntry]
) -> None:
    manifest = root.find(_OPF + "manifest")
    spine = root.find(_OPF + "spine")
    if manifest is None or spine is None:
        raise EPUBError("Missing EPUB 2 manifest or spine")
    used = {str(value) for value in root.xpath("//@id")}
    _metadata(root, used, book)
    nav_found = False
    ncx: etree._Element | None = None
    ncx_path = ""
    for item in manifest.findall(_OPF + "item"):
        href = item.get("href")
        media_type = item.get("media-type")
        if not href or not media_type:
            raise EPUBError("EPUB 2 manifest item lacks an href or media type")
        path = _resolve_href(book.package_path, href)
        entry = changed.get(path) or book.entries.get(path)
        if entry is None:
            raise EPUBError(f"EPUB 2 manifest file is missing: {path}")
        if media_type in _FONT_TYPES:
            item.set("media-type", _FONT_TYPES[media_type])
        elif media_type == XHTML_MEDIA_TYPE:
            document = parse_xhtml(entry.data, entry_name=path)
            props = set(item.get("properties", "").split())
            for nav in document.iter(f"{{{_XHTML}}}nav"):
                if "toc" in nav.get(f"{{{_EPUB}}}type", "").split():
                    props.add("nav")
                    nav_found = True
            if next(document.iter("{http://www.w3.org/2000/svg}svg"), None) is not None:
                props.add("svg")
            if props:
                item.set("properties", " ".join(sorted(props)))
        elif media_type == _NCX_MEDIA and item.get("id") == spine.get("toc"):
            normalized = _NCX_DOCTYPE.sub(rb"\1", entry.data, count=1)
            ncx = parse_xml(normalized, entry_name=path)
            ncx_path = path
            if normalized != entry.data:
                changed[path] = replace(entry, data=normalized)
    if not nav_found:
        if ncx is None:
            raise EPUBError("EPUB 2 lacks a supported table of contents")
        _add_navigation(book, changed, manifest, ncx_path, ncx, used)
    root.set("version", "3.0")
