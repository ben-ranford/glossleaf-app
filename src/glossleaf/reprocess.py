"""Recover hints whose source spans can be verified against the original EPUB."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from lxml import etree

from glossleaf.advanced import script_validator
from glossleaf.archive import Book, parse_xhtml
from glossleaf.contextual import valid_gloss
from glossleaf.render import (
    SOURCE_LENGTH,
    XHTML,
    XML_LANG,
    AnnotationPlan,
    Candidate,
    apply_plan,
    validate_plan,
)
from glossleaf.selection import Placement


@dataclass(frozen=True)
class _Annotation:
    placement: Placement
    language: str
    gloss: str
    start: int | None
    end: int


@dataclass
class _Layout:
    text: str
    structure: list[tuple[object, ...]]
    offsets: dict[tuple[etree._Element, str], int]
    annotations: list[_Annotation]


def _annotation(node: etree._Element, position: int) -> tuple[_Annotation, str] | None:
    """Recognize the release renderer's exact ruby and inline hint forms."""
    placement: Placement
    if node.tag == XHTML + "ruby" and not node.attrib and node.text and len(node) == 1:
        gloss = node[0]
        if gloss.tag != XHTML + "rt" or gloss.tail:
            return None
        placement = "above"
        base = node.text
    elif node.tag == XHTML + "span" and node.get("class") == "glossleaf-hint":
        gloss = node
        placement = "beside"
        base = ""
    else:
        return None
    if len(gloss):
        return None
    language = gloss.get("lang")
    if not language or gloss.get(XML_LANG) != language:
        return None
    allowed = {"lang", XML_LANG}
    if gloss.get("dir") == "rtl":
        allowed.add("dir")
    if placement == "beside":
        allowed.update({"class", SOURCE_LENGTH})
    if set(gloss.attrib) - allowed:
        return None

    text = gloss.text or ""
    end = position + len(base)
    if placement == "above":
        start = position
    else:
        if not text.startswith(" (") or not text.endswith(")"):
            return None
        text = text[2:-1]
        length = gloss.get(SOURCE_LENGTH)
        start = None
        if length is not None:
            if (
                len(length) > len(str(position))
                or re.fullmatch(r"[1-9][0-9]*", length) is None
                or int(length) > position
            ):
                return None
            start = position - int(length)
    return _Annotation(placement, language, text, start, end), base


def _layout(root: etree._Element) -> _Layout:
    """Read exact characters and original element boundaries without hint glosses."""
    position = 0
    parts: list[str] = []
    structure: list[tuple[object, ...]] = []
    offsets: dict[tuple[etree._Element, str], int] = {}
    annotations: list[_Annotation] = []

    def append(node: etree._Element, field: Literal["text", "tail"], text: str) -> None:
        nonlocal position
        offsets[node, field] = position
        parts.append(text)
        position += len(text)

    def walk(node: etree._Element) -> None:
        if not isinstance(node.tag, str):
            structure.append((position, etree.tostring(node, with_tail=False)))
            return
        found = _annotation(node, position)
        if found is not None:
            annotation, base = found
            annotations.append(annotation)
            append(node, "text", base)
            return
        structure.append(
            (position, "start", node.tag, tuple(sorted(node.attrib.items())))
        )
        append(node, "text", node.text or "")
        for child in node:
            walk(child)
            append(child, "tail", child.tail or "")
        structure.append((position, "end", node.tag))

    walk(root)
    return _Layout("".join(parts), structure, offsets, annotations)


def _chapter_hints(
    source: etree._Element,
    previous: etree._Element,
    candidates: list[Candidate],
    plan: AnnotationPlan,
    chapter: str,
) -> dict[str, str]:
    before, after = _layout(source), _layout(previous)
    if before.text != after.text or before.structure != after.structure:
        raise ValueError(
            f"The previous edition differs from the original source in {chapter}."
        )
    native = Counter(before.annotations)
    other: dict[tuple[int, int], list[_Annotation]] = defaultdict(list)
    for annotation in after.annotations:
        if native[annotation]:
            native[annotation] -= 1
        elif annotation.start is not None:
            other[annotation.start, annotation.end].append(annotation)
    if any(native.values()):
        raise ValueError(f"The previous edition changed an original hint in {chapter}.")

    slots = [slot for group in plan.groups(source) for slot in group]
    profile = plan.profile
    language = profile.effective_language
    valid_script = (
        None if profile.hint_type == "pronunciation" else script_validator(language)
    )
    retained = {}
    for candidate in candidates:
        if not 0 <= candidate.slot_index < len(slots):
            raise ValueError(
                f"The annotation plan has an invalid source position in {chapter}."
            )
        slot = slots[candidate.slot_index]
        hint = candidate.hint
        if (
            hint.language != language
            or not 0 <= hint.start < hint.end <= len(slot.value)
            or slot.value[hint.start : hint.end] != hint.word
        ):
            raise ValueError(
                f"The annotation plan does not match the source text in {chapter}."
            )
        offset = before.offsets[slot.element, slot.field]
        matching = other.get((offset + hint.start, offset + hint.end), ())
        if len(matching) == 1:
            old = matching[0]
            if old.language == language and (
                old.gloss == hint.text
                if valid_script is None
                else valid_gloss(old.gloss, valid_script)
            ):
                retained[candidate.id] = old.gloss
    return retained


def prior_hints(
    original: Book, previous_path: Path, plan: AnnotationPlan
) -> dict[str, str]:
    """Read validated prior glosses for exact source spans in an annotation plan."""
    validate_plan(original, plan)
    previous = Book.read(
        previous_path,
        annotated=True,
        pronunciation=plan.profile.hint_type == "pronunciation",
    )
    # Run the normal EPUB 2 and publisher repairs on a copy so intentional
    # packaging changes are accounted for before comparing editions.
    expected = replace(original, entries=dict(original.entries))
    apply_plan(expected, replace(plan, candidates=()), allow_empty=True)
    if (
        expected.package_path != previous.package_path
        or expected.entries.keys() != previous.entries.keys()
    ):
        raise ValueError("The previous edition does not match the original EPUB.")
    by_chapter: dict[str, list[Candidate]] = defaultdict(list)
    for candidate in plan.candidates:
        by_chapter[candidate.chapter].append(candidate)
    chapters = set(expected.chapters)
    if by_chapter.keys() - chapters:
        raise ValueError(
            "The annotation plan includes a chapter outside the original spine."
        )

    retained: dict[str, str] = {}
    for chapter, entry in expected.entries.items():
        existing = previous.entries[chapter].data
        if chapter not in chapters:
            if existing != entry.data:
                raise ValueError(
                    f"The editions differ in the original resource {chapter}."
                )
            continue
        retained.update(
            _chapter_hints(
                parse_xhtml(entry.data, entry_name=chapter),
                parse_xhtml(existing, entry_name=chapter),
                by_chapter.get(chapter, []),
                plan,
                chapter,
            )
        )
    return retained
