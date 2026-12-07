"""Apply vocabulary selections to XHTML without replacing source elements."""

from __future__ import annotations

import posixpath
import re
from bisect import bisect_right
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from hashlib import sha256
from itertools import accumulate, groupby
from typing import Literal
from urllib.parse import unquote, urlsplit

from lxml import etree

from glossleaf.archive import ArchiveEntry, Book, parse_xhtml, parse_xml
from glossleaf.epub2_package import promote_package
from glossleaf.locales import locale_for
from glossleaf.pronunciation import (
    PRONUNCIATION_LANGUAGES,
    matches_pronunciation_language,
    pronunciation_readings,
    publication_pronunciation_language,
)
from glossleaf.publisher import repair_publisher_defects
from glossleaf.selection import DATA_VERSION, Hint, Profile, Selector, hint_capacity

XHTML = "{http://www.w3.org/1999/xhtml}"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
SOURCE_LENGTH = "data-glossleaf-source-length"
EPUB_TYPE = "{http://www.idpf.org/2007/ops}type"
OPF = "{http://www.idpf.org/2007/opf}"
DC = "{http://purl.org/dc/elements/1.1/}"
EXCLUDED = frozenset(
    "a ruby rt rp nav aside h1 h2 h3 h4 h5 h6 pre code script style textarea "
    "audio video math svg select button template".split()
)
BLOCKS = frozenset("p div section article li td th dt dd blockquote br hr".split())
NOTES = {"noteref", "footnote", "endnote", "footnotes", "endnotes", "rearnote"}
CSS_URL = re.compile(
    r"url\(\s*(?P<quote>['\"]?)(?P<uri>.*?)(?P=quote)\s*\)", re.IGNORECASE
)
CSS_DECLARATION = re.compile(
    r"(?P<property>[-a-z]+\s*:\s*)(?P<value>[^;{}]*url\([^;{}]*\)[^;{}]*)(?P<end>;?)",
    re.IGNORECASE,
)


@dataclass
class TextSlot:
    element: etree._Element
    field: Literal["text", "tail"]
    value: str


def _declared_language(element: etree._Element) -> str | None:
    return element.get(XML_LANG) or element.get("lang")


def _slots(
    parent: etree._Element, source_language: str | None, parent_eligible: bool
) -> Iterator[TextSlot | None]:
    if parent_eligible and parent.text:
        yield TextSlot(parent, "text", parent.text)
    for child in parent:
        if isinstance(child.tag, str):
            name = etree.QName(child)
            language = _declared_language(child)
            eligible = parent_eligible
            if language is not None:
                eligible = (
                    language.lower().split("-", maxsplit=1)[0] == "en"
                    if source_language is None
                    else matches_pronunciation_language(language, source_language)
                )
            protected = (
                name.namespace != XHTML[1:-1]
                or name.localname in EXCLUDED
                or bool(NOTES.intersection(child.get(EPUB_TYPE, "").split()))
                or child.get("role") in {"doc-footnote", "doc-endnote", "doc-noteref"}
                or (source_language is None and not eligible)
                or bool(
                    {"glossleaf-hint", "glossleaf-above"}.intersection(
                        child.get("class", "").split()
                    )
                )
                or "hidden" in child.attrib
            )
            boundary = protected or not eligible or name.localname in BLOCKS
            if boundary:
                yield None
            if not protected:
                yield from _slots(child, source_language, eligible)
            if boundary:
                yield None
        if parent_eligible and child.tail:
            yield TextSlot(child, "tail", child.tail)


def _apply(slot: TextSlot, hints: list[Hint], profile: Profile) -> list[etree._Element]:
    generated = []
    # Insert from right to left so the source offsets stay valid.
    text = slot.value
    for hint in reversed(hints):
        start, end = hint.start, hint.end
        if profile.placement == "above":
            node = etree.Element(XHTML + "ruby")
            node.text = text[start:end]
            gloss = etree.SubElement(node, XHTML + "rt")
            gloss.text = hint.text
            prefix = text[:start]
        else:
            node = gloss = etree.Element(
                XHTML + "span",
                {"class": "glossleaf-hint", SOURCE_LENGTH: str(end - start)},
            )
            gloss.text = f" ({hint.text})"
            prefix = text[:end]
        generated.append(gloss)
        gloss.set("lang", hint.language)
        gloss.set(XML_LANG, hint.language)
        if (
            profile.hint_type != "pronunciation"
            and hint.language != "en"
            and locale_for(hint.language).direction == "rtl"
        ):
            gloss.set("dir", "rtl")
        node.tail = text[end:]
        if slot.field == "text":
            slot.element.insert(0, node)
            slot.element.text = prefix
        else:
            slot.element.addnext(node)
            slot.element.tail = prefix
        text = prefix
    return generated


@dataclass(frozen=True)
class Candidate:
    """A source span in the original spine document."""

    chapter: str
    slot_index: int
    hint: Hint

    @property
    def id(self) -> str:
        return f"{self.chapter}#{self.slot_index}:{self.hint.start}-{self.hint.end}"


def _groups(
    root: etree._Element,
    source_language: str | None = None,
    *,
    override_source_language: bool = False,
) -> Iterator[list[TextSlot]]:
    body = root.find(XHTML + "body")
    if body is None:
        raise ValueError("Missing XHTML body")
    eligible = True
    if source_language is None:
        for element in (root, body):
            language = _declared_language(element) or "en"
            if language.lower().split("-", maxsplit=1)[0] != "en":
                return
    elif not override_source_language:
        declared = _declared_language(body) or _declared_language(root)
        if declared is not None:
            eligible = matches_pronunciation_language(declared, source_language)
    for has_slots, run in groupby(
        _slots(body, source_language, eligible), key=lambda slot: slot is not None
    ):
        if has_slots:
            yield [slot for slot in run if slot is not None]


def _select(
    path: str,
    groups: Iterable[list[TextSlot]],
    selector: Selector | _PronunciationSelector,
) -> Iterator[Candidate]:
    index = 0
    for group in groups:
        text = "".join(slot.value for slot in group)
        boundaries = tuple(accumulate(len(slot.value) for slot in group[:-1]))
        hints = iter(selector.choose(text, inline_boundaries=boundaries))
        hint = next(hints, None)
        offset = 0
        for slot in group:
            end = offset + len(slot.value)
            while hint is not None and hint.start < end:
                # Keep a word crossing an inline formatting boundary untouched.
                if hint.end <= end:
                    yield Candidate(
                        path,
                        index,
                        replace(hint, start=hint.start - offset, end=hint.end - offset),
                    )
                hint = next(hints, None)
            index += 1
            offset = end


def _revision(book: Book) -> str:
    digest = sha256()
    for path, entry in book.entries.items():
        digest.update(sha256(path.encode()).digest())
        digest.update(sha256(entry.data).digest())
    return digest.hexdigest()


@dataclass(frozen=True)
class AnnotationPlan:
    revision: str
    profile: Profile
    candidates: tuple[Candidate, ...]
    schema_version: int = 1
    data_version: int = 1
    override_source_language: bool = False

    def groups(self, root: etree._Element) -> Iterator[list[TextSlot]]:
        return _groups(
            root,
            self.profile.source_language,
            override_source_language=self.override_source_language,
        )


class _PronunciationSelector:
    def __init__(self, profile: Profile, language: str) -> None:
        self.profile = profile
        self.language = language
        self.hint_locale = PRONUNCIATION_LANGUAGES[language].hint_locale
        self.words_seen = 0
        self.hints_emitted = 0

    def choose(self, text: str, *, inline_boundaries: Sequence[int] = ()) -> list[Hint]:
        words = list(pronunciation_readings(text, self.language))
        self.words_seen += len(words)
        capacity = hint_capacity(self.profile, self.words_seen)
        hints: list[Hint] = []
        for word in words:
            phrase = text[word[0].start : word[-1].end]
            if phrase in self.profile.known_words:
                continue
            for reading in word:
                if capacity is not None and self.hints_emitted >= capacity:
                    return hints
                boundary = bisect_right(inline_boundaries, reading.start)
                if (
                    boundary < len(inline_boundaries)
                    and inline_boundaries[boundary] < reading.end
                ):
                    continue
                source = text[reading.start : reading.end]
                if source not in self.profile.known_words:
                    hints.append(
                        Hint(
                            reading.start,
                            reading.end,
                            source,
                            source,
                            reading.text,
                            self.hint_locale,
                        )
                    )
                    self.hints_emitted += 1
        return hints


def plan_book(book: Book, profile: Profile) -> AnnotationPlan:
    selector: Selector | _PronunciationSelector
    override = profile.source_language is not None
    if profile.hint_type == "pronunciation":
        source_language = publication_pronunciation_language(
            book.languages, profile.source_language
        )
        profile = replace(profile, source_language=source_language)
        selector = _PronunciationSelector(profile, source_language)
    else:
        selector = Selector(profile)
    plan = AnnotationPlan(
        _revision(book),
        profile,
        (),
        data_version=DATA_VERSION,
        override_source_language=override,
    )
    candidates: list[Candidate] = []
    for path in dict.fromkeys(book.chapters):
        root = parse_xhtml(book.entries[path].data, entry_name=path)
        candidates.extend(_select(path, plan.groups(root), selector))
    return replace(plan, candidates=tuple(candidates))


def validate_plan(book: Book, plan: AnnotationPlan) -> None:
    """Reject a plan when its source publication has changed."""
    if _revision(book) != plan.revision:
        raise ValueError("Book changed since selection. Generate a new plan.")


def _serialize(root: etree._Element) -> bytes:
    return etree.tostring(root.getroottree(), encoding="UTF-8", xml_declaration=True)


def _serialize_xhtml5(root: etree._Element) -> bytes:
    return etree.tostring(root, encoding="UTF-8", xml_declaration=True)


def _repair_legacy_compatibility(book: Book, changed: dict[str, ArchiveEntry]) -> None:
    """Remove invalid legacy metadata without changing visible text."""
    package = parse_xml(
        book.entries[book.package_path].data, entry_name=book.package_path
    )
    resources = {
        posixpath.normpath(
            posixpath.join(posixpath.dirname(book.package_path), href)
        ): (item.get("media-type"))
        for item in package.findall(f".//{OPF}manifest/{OPF}item")
        if (href := item.get("href")) is not None
    }
    for path, media_type in resources.items():
        entry = book.entries.get(path)
        if entry is None:
            continue
        active_entry = changed.get(path, entry)
        if media_type == "application/xhtml+xml":
            root = parse_xhtml(active_entry.data, entry_name=path)
            modified = bool(root.getroottree().docinfo.doctype)
            for element in root.iter():
                if not isinstance(element.tag, str):
                    continue
                for attribute in tuple(element.attrib):
                    name = etree.QName(attribute).localname
                    if name.startswith("data-") and name != name.lower():
                        del element.attrib[attribute]
                        modified = True
                value = element.get("href")
                if element.tag == XHTML + "a" and value and value.startswith("kindle:"):
                    target = _resolve_kindle_embed(value, path, book, changed)
                    if target is not None:
                        element.set("href", target)
                        modified = True
            if modified:
                changed[path] = replace(active_entry, data=_serialize_xhtml5(root))
        elif media_type == "text/css":
            try:
                stylesheet = active_entry.data.decode("utf-8")
            except UnicodeDecodeError:
                continue
            repaired = CSS_DECLARATION.sub(
                _css_declaration_replacer(path, book), stylesheet
            )
            if repaired != stylesheet:
                changed[path] = replace(active_entry, data=repaired.encode("utf-8"))


def _replace_missing_css_url(
    match: re.Match[str], stylesheet_path: str, book: Book
) -> str:
    uri = unquote(match.group("uri").strip())
    parsed = urlsplit(uri)
    if parsed.scheme or parsed.netloc or not parsed.path:
        return match.group(0)
    resource_path = posixpath.normpath(
        posixpath.join(posixpath.dirname(stylesheet_path), parsed.path)
    )
    return match.group(0) if resource_path in book.entries else "none"


def _resolve_kindle_embed(
    value: str, source_path: str, book: Book, changed: dict[str, ArchiveEntry]
) -> str | None:
    """Resolve a Kindle image embed through an image-only spine document."""
    parsed = urlsplit(value)
    match = re.fullmatch(r"embed:(\d+)", parsed.path)
    if match is None:
        return None
    package = parse_xml(
        book.entries[book.package_path].data, entry_name=book.package_path
    )
    resources = {
        posixpath.normpath(
            posixpath.join(posixpath.dirname(book.package_path), href)
        ): (item.get("media-type"), item.get("id"))
        for item in package.findall(f".//{OPF}manifest/{OPF}item")
        if (href := item.get("href")) is not None
    }
    stem = int(match.group(1))
    candidates = [
        resource
        for resource, (media_type, _) in resources.items()
        if media_type is not None
        and media_type.startswith("image/")
        and posixpath.splitext(posixpath.basename(resource))[0].isdigit()
        and int(posixpath.splitext(posixpath.basename(resource))[0]) == stem
    ]
    if len(candidates) != 1:
        return None
    image_path = candidates[0]
    pages = []
    for chapter_path in book.chapters:
        entry = changed.get(chapter_path, book.entries[chapter_path])
        document = parse_xhtml(entry.data, entry_name=chapter_path)
        body = document.find(XHTML + "body")
        if body is None or "".join(body.itertext()).strip():
            continue
        image_sources = body.xpath(
            ".//xhtml:img/@src | .//svg:image/@href | .//svg:image/@xlink:href",
            namespaces={
                "xhtml": XHTML[1:-1],
                "svg": "http://www.w3.org/2000/svg",
                "xlink": "http://www.w3.org/1999/xlink",
            },
        )
        displayed = {
            posixpath.normpath(posixpath.join(posixpath.dirname(chapter_path), uri))
            for uri in image_sources
        }
        if displayed == {image_path}:
            pages.append(chapter_path)
    if len(pages) != 1:
        return None
    return posixpath.relpath(pages[0], posixpath.dirname(source_path))


def _css_declaration_replacer(
    stylesheet_path: str, book: Book
) -> Callable[[re.Match[str]], str]:
    def replace_declaration(match: re.Match[str]) -> str:
        def replace_url(url: re.Match[str]) -> str:
            return _replace_missing_css_url(url, stylesheet_path, book)

        value = CSS_URL.sub(replace_url, match.group("value"))
        return f"{match.group('property')}{value}{match.group('end')}"

    return replace_declaration


def apply_plan(book: Book, plan: AnnotationPlan, *, allow_empty: bool = False) -> None:
    """Apply selections from this revision, without running selection again."""
    validate_plan(book, plan)
    if not plan.candidates and not allow_empty:
        return
    if any(not candidate.hint.text for candidate in plan.candidates):
        raise ValueError("Resolve advanced hints before rendering this plan.")
    package = book.entries[book.package_path]
    package_root = parse_xml(package.data, entry_name=book.package_path)
    changed = {}
    for path, candidates in groupby(plan.candidates, key=lambda item: item.chapter):
        entry = book.entries[path]
        root = parse_xhtml(entry.data, entry_name=path)
        original = "".join(root.itertext())
        slots = [slot for group in plan.groups(root) for slot in group]
        generated = []
        for slot_index, items in groupby(candidates, key=lambda item: item.slot_index):
            generated.extend(
                _apply(slots[slot_index], [item.hint for item in items], plan.profile)
            )
        changed[path] = replace(entry, data=_serialize(root))
        # Clear only the inserted gloss text to verify an exact source-text round trip.
        for node in generated:
            node.text = ""
        if "".join(root.itertext()) != original:
            raise ValueError(f"Rendering changed the source text in {path}")
    if package_root.get("version") == "2.0":
        _repair_legacy_compatibility(book, changed)
        promote_package(package_root, book, changed)
    metadata = package_root.find(OPF + "metadata")
    if metadata is None:
        raise ValueError("Missing package metadata")
    etree.SubElement(metadata, DC + "contributor").text = "Glossleaf annotation engine"
    changed[book.package_path] = replace(package, data=_serialize(package_root))
    working = replace(book, entries={**book.entries, **changed})
    repair_publisher_defects(working)
    book.entries.update(working.entries)


def annotate_book(book: Book, profile: Profile) -> int:
    plan = plan_book(book, profile)
    apply_plan(book, plan)
    return len(plan.candidates)
