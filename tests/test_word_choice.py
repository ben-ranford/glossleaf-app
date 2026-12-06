"""Exercise vocabulary selection and EPUB export through the public CLI."""

import json
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from zipfile import ZipFile

import pytest
from lxml import etree

from glossleaf.cli import main
from glossleaf.lmstudio import LMStudio
from glossleaf.render import XHTML, XML_LANG
from glossleaf.responses import ResponsesReply

GENERATOR = Path(__file__).parent / "fixtures/rendering/build_fixture.py"

PARAGRAPHS = (
    "She gave an unequivocal answer.",
    "The meticulous work took a full day.",
    "We followed a circuitous route.",
    "His decision was irrevocable.",
    "The timekeeper rang the bell. The clerk felt aggrieved by the decision.",
    "The company sold stocks as their value fell.",
    "The stock rose after a forlorn team outmaneuvered its rivals.",
)
GLOSSES = {
    "unequivocal": "明确的",
    "meticulous": "一丝不苟的",
    "circuitous": "迂回的",
    "irrevocable": "不可撤销的",
    "aggrieved": "愤愤不平的",
    "forlorn": "孤苦的",
    "outmaneuvered": "智胜",
}


def _write_book(path: Path, paragraphs: Sequence[str]) -> None:
    fixture = path.parent / "fixture.epub"
    subprocess.run(
        [sys.executable, str(GENERATOR), "--plain", "--output", str(fixture)],
        check=True,
    )
    with ZipFile(fixture) as base, ZipFile(path, "w") as book:
        chapter = etree.fromstring(base.read("control.xhtml"))
        body = chapter.find(f"{XHTML}body")
        assert body is not None
        for paragraph in body.findall(f"{XHTML}p"):
            body.remove(paragraph)
        for text in paragraphs:
            etree.SubElement(body, f"{XHTML}p").text = text
        for entry in base.infolist():
            data = (
                etree.tostring(chapter)
                if entry.filename == "control.xhtml"
                else base.read(entry)
            )
            book.writestr(entry, data)


@pytest.mark.parametrize(
    ("level", "late_verb"), [("B1", True), ("B1", False), ("B2", True)]
)
def test_annotates_difficult_words_throughout_the_book(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    level: str,
    late_verb: bool,
) -> None:
    source = tmp_path / "source.epub"
    output = tmp_path / "annotated.epub"
    paragraphs = PARAGRAPHS if late_verb else PARAGRAPHS[::-1]
    _write_book(source, paragraphs)
    original_bytes = source.read_bytes()
    requested_words: list[str] = []

    def respond(_: LMStudio, body: bytes, timeout: float) -> ResponsesReply:
        assert timeout > 0
        request = json.loads(body)
        passage = json.loads(request["messages"][1]["content"])
        assert (passage["level"], passage["language"]) == (level, "zh-Hans")
        records = []
        for term in passage["terms"]:
            word = term["phrase"]
            requested_words.append(word)
            gloss = GLOSSES.get(word)
            records.append({"id": term["id"], "gloss": gloss, "skip": gloss is None})
        return ResponsesReply(json.dumps({"records": records}), 50, 40, None)

    monkeypatch.setattr(LMStudio, "_send_with_timeout", respond)
    status = main(
        [
            "annotate",
            str(source),
            "--output",
            str(output),
            "--level",
            level,
            "--hint-type",
            "translate",
            "--language",
            "zh-Hans",
            "--advanced-provider",
            "lmstudio",
            "--model",
            "word-choice-test",
            "--json",
        ]
    )

    report = json.loads(capsys.readouterr().out)
    assert status == 0
    assert report["validator"] == "passed"
    assert report["provider_requests"] > 3
    assert {"aggrieved", "timekeeper", "outmaneuvered"} <= set(requested_words)
    if level == "B2":
        assert {"stock", "stocks"}.isdisjoint(requested_words)

    with ZipFile(output) as annotated:
        chapter = etree.fromstring(annotated.read("control.xhtml"))
    ruby = chapter.findall(f".//{XHTML}ruby")
    expected_order = [
        word for paragraph in paragraphs for word in GLOSSES if word in paragraph
    ]
    assert [hint.text for hint in ruby] == expected_order
    for hint, word in zip(ruby, expected_order, strict=True):
        gloss = hint.find(f"{XHTML}rt")
        assert gloss is not None
        assert (gloss.text, gloss.get(XML_LANG)) == (GLOSSES[word], "zh-Hans")
    etree.strip_elements(chapter, f"{XHTML}rt", with_tail=False)
    assert [
        "".join(paragraph.itertext()) for paragraph in chapter.findall(f".//{XHTML}p")
    ] == list(paragraphs)
    assert source.read_bytes() == original_bytes
