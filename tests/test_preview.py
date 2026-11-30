import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from glossleaf.archive import Book
from glossleaf.preview import (
    _Excerpt,
    _excerpt,
    _passage_candidates,
    _PreviewHint,
    _segments,
    compare,
    sample_bytes,
)
from glossleaf.render import plan_book
from glossleaf.selection import Placement, Profile


def sample(tmp_path: Path) -> Book:
    path = tmp_path / "sample.epub"
    path.write_bytes(sample_bytes())
    return Book.read(path)


def test_sample_uses_the_normal_sparse_selection_path(tmp_path: Path) -> None:
    book = sample(tmp_path)

    plan = plan_book(book, Profile())

    assert len(plan.candidates) >= 2
    assert {candidate.hint.word for candidate in plan.candidates} >= {"eddy", "silt"}


def test_sample_is_a_valid_epub(tmp_path: Path) -> None:
    path = tmp_path / "sample.epub"
    path.write_bytes(sample_bytes())

    subprocess.run(["epubcheck", str(path)], check=True)


@pytest.mark.parametrize("placement", ["above", "beside"])
def test_compare_uses_source_text_and_the_existing_plan(
    tmp_path: Path, placement: Placement
) -> None:
    book = sample(tmp_path)
    plan = plan_book(book, Profile(placement=placement))

    before, after = compare(book, plan)

    assert before in book.entries[book.chapters[0]].data.decode("utf-8")
    assert "".join(segment["text"] for segment in after) == before
    assert any(segment.get("hint") for segment in after)
    assert all("hint" not in segment or segment["hint"] for segment in after)


def test_compare_rejects_empty_and_stale_plans(tmp_path: Path) -> None:
    book = sample(tmp_path)
    empty = replace(plan_book(book, Profile()), candidates=())
    with pytest.raises(ValueError, match="No eligible"):
        compare(book, empty)

    plan = plan_book(book, Profile())
    chapter = book.chapters[0]
    book.entries[chapter] = replace(book.entries[chapter], data=b"changed")
    with pytest.raises(ValueError, match="changed since selection"):
        compare(book, plan)


def test_compare_bounds_the_passage_and_checks_its_limit(tmp_path: Path) -> None:
    book = sample(tmp_path)
    plan = plan_book(book, Profile())

    before, after = compare(book, plan, maximum=100)

    assert len(before) <= 100
    assert "".join(segment["text"] for segment in after) == before
    with pytest.raises(ValueError, match="positive"):
        compare(book, plan, maximum=0)
    with pytest.raises(ValueError, match="too short"):
        compare(book, plan, maximum=1)


def test_compare_keeps_adjacent_inline_text_in_the_same_passage(tmp_path: Path) -> None:
    book = sample(tmp_path)
    chapter = book.chapters[0]
    book.entries[chapter] = replace(
        book.entries[chapter],
        data=(
            b'<html xmlns="http://www.w3.org/1999/xhtml"><body><p>'
            b"A <em>quiet</em> eddy spun in the water near the river.</p>"
            b"</body></html>"
        ),
    )
    plan = plan_book(book, Profile())

    before, after = compare(book, plan)

    assert before == "A quiet eddy spun in the water near the river."
    assert "".join(segment["text"] for segment in after) == before


def test_segments_accepts_an_excerpt_made_only_of_a_hint() -> None:
    assert _segments(_Excerpt("eddy", 3, 7), [_PreviewHint(3, 7, "swirl")]) == [
        {"text": "eddy", "hint": "swirl"}
    ]


def test_preview_helpers_reject_a_missing_slot_and_keep_a_distant_hint(
    tmp_path: Path,
) -> None:
    book = sample(tmp_path)
    plan = plan_book(book, Profile())
    with pytest.raises(ValueError, match="does not match"):
        _passage_candidates(book, plan, replace(plan.candidates[0], slot_index=99))

    source = "plain " * 20 + "eddy"
    excerpt = _excerpt(source, _PreviewHint(len(source) - 4, len(source), "swirl"), 10)
    assert excerpt.text.endswith("eddy")


def test_excerpt_stays_bounded_beside_a_long_unbroken_run() -> None:
    source = "x" * 100 + "eddy" + "y" * 100
    excerpt = _excerpt(source, _PreviewHint(100, 104, "swirl"), 5)

    assert len(excerpt.text) == 5
    assert excerpt.text.endswith("eddy")
