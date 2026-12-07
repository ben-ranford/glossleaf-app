"""Create a bounded, source-faithful passage preview from an annotation plan."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from io import BytesIO
from typing import Final
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

from glossleaf.archive import Book, parse_xhtml
from glossleaf.render import AnnotationPlan, Candidate, TextSlot, validate_plan

_MAXIMUM_PASSAGE_CHARACTERS: Final = 900
_SAMPLE_TITLE: Final = "The Marsh Path"
_SAMPLE_IDENTIFIER: Final = "urn:uuid:5bb40c12-3b1d-4c7f-9cc5-7a2783c82a31"
_SAMPLE_PASSAGES: Final = (
    "Before breakfast, Inez took the narrow track behind the old mill. Rain had "
    "ended at dawn, and the river carried leaves through a bright eddy that spun "
    "beside the bridge. She paused to listen for the heron, then wrote the time in "
    "her notebook and followed the bank toward the marsh.",
    "The path crossed a meadow where wet grass leaned over her boots. A farmer was "
    "mending a gate and waved from the lane. Inez asked about the weather, and he "
    "pointed to a line of clear sky beyond the hill. She thanked him, packed away "
    "her pencil, and kept walking at an easy pace.",
    "At the bend, brown silt settled in the river after the night rain. Inez found "
    "a flat stone, sat beside the water, and sketched the ripples until the church "
    "bell rang. Then she folded the page, checked the path ahead, and started home "
    "before the afternoon clouds returned.",
)


@dataclass(frozen=True)
class _Excerpt:
    text: str
    start: int
    end: int


@dataclass(frozen=True)
class _PreviewHint:
    start: int
    end: int
    text: str


def compare(
    book: Book, plan: AnnotationPlan, maximum: int = _MAXIMUM_PASSAGE_CHARACTERS
) -> tuple[str, list[dict[str, str]]]:
    """Return an original excerpt and the planned hint segments for that excerpt.

    The segments concatenate to the original excerpt. Entries with ``hint`` are
    selected words, so callers may choose their own safe presentation without
    selecting words again or parsing generated XHTML.
    """
    if maximum < 1:
        raise ValueError("maximum must be positive")
    validate_plan(book, plan)
    if not plan.candidates:
        raise ValueError("No eligible words are available for preview.")

    source, candidates = _passage_candidates(book, plan, plan.candidates[0])
    excerpt = _excerpt(source, candidates[0], maximum)
    selected = [
        candidate
        for candidate in candidates
        if candidate.start >= excerpt.start and candidate.end <= excerpt.end
    ]
    return excerpt.text, _segments(excerpt, selected)


def _chapter_groups(
    book: Book, chapter: str, plan: AnnotationPlan
) -> list[list[TextSlot]]:
    root = parse_xhtml(book.entries[chapter].data, entry_name=chapter)
    return list(plan.groups(root))


def _passage_candidates(
    book: Book, plan: AnnotationPlan, target: Candidate
) -> tuple[str, list[_PreviewHint]]:
    slot_number = 0
    for group in _chapter_groups(book, target.chapter, plan):
        next_slot_number = slot_number + len(group)
        if slot_number <= target.slot_index < next_slot_number:
            source = "".join(slot.value for slot in group)
            offsets: list[int] = []
            offset = 0
            for slot in group:
                offsets.append(offset)
                offset += len(slot.value)
            hints = [
                _PreviewHint(
                    start=offsets[candidate.slot_index - slot_number]
                    + candidate.hint.start,
                    end=offsets[candidate.slot_index - slot_number]
                    + candidate.hint.end,
                    text=candidate.hint.text,
                )
                for candidate in plan.candidates
                if candidate.chapter == target.chapter
                and slot_number <= candidate.slot_index < next_slot_number
            ]
            return source, hints
        slot_number = next_slot_number
    raise ValueError("Annotation plan does not match the chapter text.")


def _excerpt(source: str, candidate: _PreviewHint, maximum: int) -> _Excerpt:
    if maximum < candidate.end - candidate.start:
        raise ValueError("maximum is too short to show the selected word")
    if len(source) <= maximum:
        return _Excerpt(source, 0, len(source))
    room_before = max(0, maximum // 3)
    requested_start = max(0, candidate.start - room_before)
    natural_start = _word_start(source, requested_start)
    start = max(natural_start, candidate.end - maximum)
    end = min(len(source), start + maximum)
    return _Excerpt(source[start:end], start, end)


def _word_start(text: str, position: int) -> int:
    while position > 0 and not text[position - 1].isspace():
        position -= 1
    return position


def _segments(
    excerpt: _Excerpt, candidates: Iterable[_PreviewHint]
) -> list[dict[str, str]]:
    segments: list[dict[str, str]] = []
    position = excerpt.start
    for candidate in candidates:
        if candidate.start > position:
            segments.append(
                {
                    "text": excerpt.text[
                        position - excerpt.start : candidate.start - excerpt.start
                    ]
                }
            )
        segments.append(
            {
                "text": excerpt.text[
                    candidate.start - excerpt.start : candidate.end - excerpt.start
                ],
                "hint": candidate.text,
            }
        )
        position = candidate.end
    if position < excerpt.end:
        segments.append({"text": excerpt.text[position - excerpt.start :]})
    return segments


def sample_bytes() -> bytes:
    """Build a small original EPUB that exercises the normal selection path."""
    files = {
        "mimetype": "application/epub+zip",
        "META-INF/container.xml": _container(),
        "book.opf": _package(),
        "nav.xhtml": _xhtml(
            _SAMPLE_TITLE,
            (
                '<nav epub:type="toc"><h1>The Marsh Path</h1><ol><li>'
                '<a href="chapter.xhtml">The Marsh Path</a></li></ol></nav>'
            ),
        ),
        "chapter.xhtml": _xhtml(
            _SAMPLE_TITLE,
            "<h1>The Marsh Path</h1>"
            + "".join(f"<p>{passage}</p>" for passage in _SAMPLE_PASSAGES),
        ),
    }
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        for name, content in files.items():
            entry = ZipInfo(name)
            entry.compress_type = ZIP_STORED if name == "mimetype" else ZIP_DEFLATED
            archive.writestr(entry, content.encode("utf-8"))
    return stream.getvalue()


def _xhtml(title: str, body: str) -> str:
    return (
        '<html xmlns="http://www.w3.org/1999/xhtml" '
        'xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="en" lang="en">'
        f"<head><title>{title}</title></head><body>{body}</body></html>"
    )


def _container() -> str:
    return (
        '<container version="1.0" '
        'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<rootfiles><rootfile full-path="book.opf" '
        'media-type="application/oebps-package+xml"/></rootfiles></container>'
    )


def _package() -> str:
    return (
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
        'unique-identifier="book-id">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f'<dc:identifier id="book-id">{_SAMPLE_IDENTIFIER}</dc:identifier>'
        f"<dc:title>{_SAMPLE_TITLE}</dc:title><dc:language>en</dc:language>"
        "<dc:creator>Glossleaf</dc:creator>"
        '<meta property="dcterms:modified">2026-11-24T00:00:00Z</meta>'
        "</metadata><manifest>"
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" '
        'properties="nav"/><item id="chapter" href="chapter.xhtml" '
        'media-type="application/xhtml+xml"/></manifest><spine>'
        '<itemref idref="chapter"/></spine></package>'
    )
