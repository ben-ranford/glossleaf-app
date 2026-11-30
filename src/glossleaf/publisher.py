"""Repair limited publisher defects in the generated copy of an EPUB."""

from __future__ import annotations

import posixpath
import re
from dataclasses import replace
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from lxml import etree

from glossleaf.archive import DC_NS, OPF_NS, Book, parse_xhtml, parse_xml

XHTML = "{http://www.w3.org/1999/xhtml}"
OPF = f"{{{OPF_NS}}}"
DC = f"{{{DC_NS}}}"
NCX = "{http://www.daisy.org/z3986/2005/ncx/}"
URI_PATH_SAFE = "/:@!$&'()*+,;=-._~%"
URI_QUERY_SAFE = URI_PATH_SAFE + "?"
ISBN13_SCHEME = "onix:codelist5"
ISBN13_CODE = "15"


def repair_publisher_defects(book: Book) -> None:
    """Repair validated conformance defects in-memory before publication.

    The source EPUB is never written. Each repair is idempotent and applies
    only when its structural preconditions establish the intended value.
    """
    package = book.entries[book.package_path]
    root = parse_xml(package.data, entry_name=book.package_path)
    metadata = root.find(OPF + "metadata")
    if metadata is None:
        raise ValueError("Missing package metadata")
    identifier = _unique_identifier(root, metadata)
    title = _publication_title(metadata)
    changed_package = _repair_identifier_type(metadata)
    manifest = root.findall(f".//{OPF}manifest/{OPF}item")
    for item in manifest:
        href = item.get("href")
        assert href is not None
        path = _manifest_path(book.package_path, href)
        media_type = item.get("media-type")
        if media_type == "application/xhtml+xml":
            _repair_xhtml(book, path, title)
        elif media_type == "application/x-dtbncx+xml" and identifier:
            _repair_ncx_identifier(book, path, identifier[1])
    if changed_package:
        book.entries[book.package_path] = replace(
            package, data=etree.tostring(root, encoding="UTF-8", xml_declaration=True)
        )


def _manifest_path(package_path: str, href: str) -> str:
    return posixpath.normpath(
        posixpath.join(posixpath.dirname(package_path), unquote(href.split("#", 1)[0]))
    )


def _unique_identifier(
    root: etree._Element, metadata: etree._Element
) -> tuple[str, str] | None:
    identifier_id = root.get("unique-identifier")
    if not identifier_id:
        return None
    for candidate in metadata.findall(DC + "identifier"):
        value = (candidate.text or "").strip()
        if candidate.get("id") == identifier_id and value:
            return identifier_id, value
    return None


def _publication_title(metadata: etree._Element) -> str | None:
    for candidate in metadata.findall(DC + "title"):
        value = (candidate.text or "").strip()
        if value:
            return value
    return None


def _repair_identifier_type(metadata: etree._Element) -> bool:
    identifier_targets = {
        candidate.get("id")
        for candidate in metadata.findall(DC + "identifier")
        if candidate.get("id")
    }
    source_targets = {
        candidate.get("id")
        for candidate in metadata.findall(DC + "source")
        if candidate.get("id")
    }
    changed = False
    for meta in metadata.findall(OPF + "meta"):
        if meta.get("property") != "identifier-type":
            continue
        refines = meta.get("refines")
        if refines is None:
            continue
        target = refines.removeprefix("#")
        if target in identifier_targets or target in source_targets:
            if not refines.startswith("#"):
                meta.set("refines", f"#{target}")
                changed = True
            continue
        isbn_identifier = _isbn13_identifier(metadata, meta)
        if isbn_identifier is not None:
            meta.set("refines", f"#{isbn_identifier}")
            changed = True
    return changed


def _isbn13_identifier(
    metadata: etree._Element, identifier_type: etree._Element
) -> str | None:
    """Return a sole checksum-valid ISBN-13 target for a declared ONIX type."""
    if (
        identifier_type.get("scheme") != ISBN13_SCHEME
        or (identifier_type.text or "").strip() != ISBN13_CODE
    ):
        return None
    matches = [
        candidate.get("id")
        for candidate in metadata.findall(DC + "identifier")
        if candidate.get("id") and _is_isbn13((candidate.text or "").strip())
    ]
    return matches[0] if len(matches) == 1 else None


def _is_isbn13(value: str) -> bool:
    digits = value.replace("-", "").replace(" ", "")
    if len(digits) != 13 or not digits.isdigit():
        return False
    total = sum(
        int(digit) * (1 if index % 2 == 0 else 3)
        for index, digit in enumerate(digits[:12])
    )
    return (10 - total % 10) % 10 == int(digits[-1])


def _repair_ncx_identifier(book: Book, path: str, identifier: str) -> None:
    entry = book.entries[path]
    root = parse_xml(entry.data, entry_name=path)
    changed = False
    for meta in root.findall(f".//{NCX}meta"):
        if meta.get("name") == "dtb:uid" and meta.get("content") != identifier:
            meta.set("content", identifier)
            changed = True
    if changed:
        book.entries[path] = replace(
            entry, data=etree.tostring(root, encoding="UTF-8", xml_declaration=True)
        )


def _repair_xhtml(book: Book, path: str, publication_title: str | None) -> None:
    entry = book.entries[path]
    root = parse_xhtml(entry.data, entry_name=path)
    changed = False
    title = root.find(f"{XHTML}head/{XHTML}title")
    if (
        title is not None
        and not "".join(title.itertext()).strip()
        and publication_title
    ):
        title.text = publication_title
        changed = True
    for element in root.iter():
        href = element.get("href")
        if href is None:
            continue
        repaired = _repair_external_uri(href)
        if repaired != href:
            element.set("href", repaired)
            changed = True
    if changed:
        book.entries[path] = replace(
            entry, data=etree.tostring(root, encoding="UTF-8", xml_declaration=True)
        )


def _repair_external_uri(value: str) -> str:
    """Encode bad path whitespace and recover a whitespace-split authority."""
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return value
    authority = parts.netloc
    path = parts.path
    decoded_authority = unquote(authority)
    split_authority = re.split(r"\s+", decoded_authority, maxsplit=1)
    authority_has_whitespace = len(split_authority) == 2 and all(split_authority)
    component_has_whitespace = any(
        any(character.isspace() for character in component)
        for component in (path, parts.query, parts.fragment)
    )
    if not authority_has_whitespace and not component_has_whitespace:
        return value
    if authority_has_whitespace:
        authority, misplaced_path = split_authority
        path = f"/{quote(misplaced_path, safe=URI_PATH_SAFE)}{path}"
    repaired = urlunsplit(
        (
            parts.scheme,
            authority,
            quote(path, safe=URI_PATH_SAFE),
            quote(parts.query, safe=URI_QUERY_SAFE),
            quote(parts.fragment, safe=URI_QUERY_SAFE),
        )
    )
    return repaired
