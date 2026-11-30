"""Build a deterministic EPUB for placement or end-to-end tests."""

import argparse
from html import escape
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

TITLE = "The Bell Line"
HINTS = {
    "eddy": ("en", "swirl"),
    "silt": ("zh-Hans", "泥沙"),
    "slackened": ("en", "began to pull less hard"),
}
# Each rendering shares the same text, paragraphs and deliberate line break.
PASSAGE = (
    "Mae lowered a brass bell from the bridge. An {eddy} spun a pear leaf "
    "around the rope. Down in the brown water the bell filled with {silt}.",
    "On the third pull the line {slackened}{br}"
    "and a small black boot broke the surface, its buckle caught on the bell. "
    "From the bank her brother called for his other boot.",
)
CHAPTERS = {"control": "Control", "above": "Above", "beside": "Beside"}


def xhtml(title: str, body: str) -> str:
    return f"""<html xmlns="http://www.w3.org/1999/xhtml"
      xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="en" lang="en">
  <head><title>{title}</title></head>
  <body>{body}</body>
</html>"""


def chapter(mode: str) -> str:
    words = {}
    for word, (lang, hint) in HINTS.items():
        if mode == "above":
            words[word] = (
                f'<ruby>{word}<rt xml:lang="{lang}" lang="{lang}">'
                f"{escape(hint)}</rt></ruby>"
            )
        elif mode == "beside":
            words[word] = (
                f'{word}<span class="glossleaf-hint" xml:lang="{lang}" lang="{lang}">'
                f" ({escape(hint)})</span>"
            )
        else:
            words[word] = word
    paragraphs = [p.format(br="<br/>", **words) for p in PASSAGE]
    title = CHAPTERS[mode]
    return xhtml(
        title, f"<h1>{title}</h1>" + "".join(f"<p>{p}</p>" for p in paragraphs)
    )


def build(path: Path, plain: bool = False) -> None:
    chapters = {"control": "Control"} if plain else CHAPTERS
    toc = "".join(
        f'<li><a href="{key}.xhtml">{title}</a></li>' for key, title in chapters.items()
    )
    navigation = xhtml(
        TITLE, f'<nav epub:type="toc"><h1>{TITLE}</h1><ol>{toc}</ol></nav>'
    )
    manifest = "".join(
        f'<item id="{key}" href="{key}.xhtml" media-type="application/xhtml+xml"/>'
        for key in chapters
    )
    spine = "".join(f'<itemref idref="{key}"/>' for key in chapters)
    identifier = "urn:uuid:ae82dbd1-02ae-44ff-8cf9-61295dd54d22"
    package = f"""<package xmlns="http://www.idpf.org/2007/opf" version="3.0"
  unique-identifier="book-id">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="book-id">{identifier}</dc:identifier>
    <dc:title>{TITLE}</dc:title>
    <dc:language>en</dc:language>
    <dc:creator>Glossleaf</dc:creator>
    <meta property="dcterms:modified">2026-11-24T00:00:00Z</meta>
  </metadata>
  <manifest>
  <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
    {manifest}
  </manifest>
  <spine>{spine}</spine>
</package>"""
    files = {
        "mimetype": "application/epub+zip",
        "META-INF/container.xml": """<container version="1.0"
  xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="book.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>""",
        "book.opf": package,
        "nav.xhtml": navigation,
        **{f"{key}.xhtml": chapter(key) for key in chapters},
    }
    with ZipFile(path, "w") as book:
        for name, content in files.items():
            entry = ZipInfo(name)  # Fixed timestamps keep repeat builds identical.
            entry.compress_type = ZIP_STORED if name == "mimetype" else ZIP_DEFLATED
            book.writestr(entry, content.encode("utf-8"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=Path(__file__).with_name("placement.epub")
    )
    parser.add_argument(
        "--plain", action="store_true", help="build just the control passage"
    )
    args = parser.parse_args()
    build(args.output, args.plain)
