import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

FIXTURE = Path(__file__).parent / "fixtures" / "rendering"


def test_rebuild_and_validate_fixture(tmp_path: Path) -> None:
    path = tmp_path / "placement.epub"
    subprocess.run(
        [sys.executable, str(FIXTURE / "build_fixture.py"), "--output", str(path)],
        check=True,
    )
    assert path.read_bytes() == (FIXTURE / "placement.epub").read_bytes()
    subprocess.run(["epubcheck", str(path)], check=True)
    with ZipFile(path) as archive:
        docs = [
            ElementTree.fromstring(archive.read(f"{mode}.xhtml"))
            for mode in ("control", "above", "beside")
        ]
    hints = [node.text for node in docs[1].iterfind(".//{*}rt")]
    assert hints == ["swirl", "泥沙", "began to pull less hard"]
    assert [node.text for node in docs[2].iterfind(".//{*}span")] == [
        f" ({hint})" for hint in hints
    ]
    passages = []
    for doc in docs:
        for parent in doc.iter():
            for child in list(parent):
                if child.tag.endswith(("}rt", "}span")):
                    # Hint spans precede source punctuation held in the XML tail.
                    child.text = ""
        passages.append(["".join(p.itertext()) for p in doc.findall(".//{*}p")])
    assert passages[0] == passages[1] == passages[2]
