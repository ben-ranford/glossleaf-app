from __future__ import annotations

# XML fixture strings retain their source shape, which exceeds the code line limit.
# ruff: noqa: E501
import os
import stat
import zlib
from pathlib import Path
from typing import cast
from zipfile import ZIP_BZIP2, ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

import pytest

import glossleaf.archive as archive_module
from glossleaf.archive import (
    CONTAINER_PATH,
    Book,
    EPUBError,
    parse_xhtml,
    parse_xml,
)


def make_epub(path: Path, *, entries: dict[str, bytes] | None = None) -> None:
    default_entries = {
        "mimetype": b"application/epub+zip",
        CONTAINER_PATH: b"""<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
          <rootfiles><rootfile full-path="OEBPS/book.opf" media-type="application/oebps-package+xml"/></rootfiles>
          </container>""",
        "OEBPS/book.opf": b"""<package xmlns="http://www.idpf.org/2007/opf" version="3.0"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:language>en</dc:language></metadata>
          <manifest><item id="chapter" href="text/chapter.xhtml" media-type="application/xhtml+xml"/></manifest>
          <spine><itemref idref="chapter"/></spine></package>""",
        "OEBPS/text/chapter.xhtml": b"<html xmlns='http://www.w3.org/1999/xhtml'><body><p>Hello.</p></body></html>",
    }
    with ZipFile(path, "w") as archive:
        for name, content in (entries or default_entries).items():
            archive.writestr(
                name, content, ZIP_STORED if name == "mimetype" else ZIP_DEFLATED
            )


def package(
    *,
    metadata: str = "<dc:language>en</dc:language>",
    manifest: str | None = None,
    spine: str | None = None,
    version: str = "3.0",
) -> bytes:
    manifest = (
        manifest
        or '<item id="chapter" href="text/chapter.xhtml" media-type="application/xhtml+xml"/>'
    )
    spine = spine or '<itemref idref="chapter"/>'
    return f"""<package xmlns="http://www.idpf.org/2007/opf" version="{version}"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">{metadata}</metadata><manifest>{manifest}</manifest><spine>{spine}</spine></package>""".encode()


def epub_with_package(path: Path, package_xml: bytes) -> None:
    entries = {
        "mimetype": b"application/epub+zip",
        CONTAINER_PATH: b"""<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>""",
        "OEBPS/book.opf": package_xml,
        "OEBPS/text/chapter.xhtml": b"<html xmlns='http://www.w3.org/1999/xhtml'><body/></html>",
    }
    make_epub(path, entries=entries)


def test_reads_source_order_and_xhtml_spine(tmp_path: Path) -> None:
    path = tmp_path / "book.epub"
    make_epub(path)

    book = Book.read(path)

    assert list(book.entries) == [
        "mimetype",
        CONTAINER_PATH,
        "OEBPS/book.opf",
        "OEBPS/text/chapter.xhtml",
    ]
    assert book.package_path == "OEBPS/book.opf"
    assert book.chapters == ("OEBPS/text/chapter.xhtml",)
    assert book.entries["mimetype"].info.compress_type == ZIP_STORED


def test_reads_an_equivalent_directory_epub_bundle(tmp_path: Path) -> None:
    archive_path = tmp_path / "source.epub"
    bundle_path = tmp_path / "source"
    make_epub(archive_path)
    with ZipFile(archive_path) as archive:
        archive.extractall(bundle_path)

    book = Book.read(bundle_path)

    assert book.package_path == "OEBPS/book.opf"
    assert book.chapters == ("OEBPS/text/chapter.xhtml",)
    assert list(book.entries)[:2] == ["mimetype", CONTAINER_PATH]
    assert book.entries["mimetype"].info.compress_type == ZIP_STORED


def test_rejects_missing_file_and_non_zip_input(tmp_path: Path) -> None:
    with pytest.raises(EPUBError, match="not a regular file"):
        Book.read(tmp_path / "missing.epub")
    invalid = tmp_path / "not-an-epub.epub"
    invalid.write_text("not a zip")
    with pytest.raises(EPUBError, match="valid ZIP"):
        Book.read(invalid)

    too_large = tmp_path / "too-large.epub"
    with too_large.open("wb") as stream:
        stream.truncate(64 * 1024 * 1024 + 1)
    with pytest.raises(EPUBError, match="compressed size"):
        Book.read(too_large)


def test_wraps_operating_system_read_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "book.epub"
    path.write_bytes(b"placeholder")

    def raise_os_error(_: Path) -> None:
        raise OSError("unavailable")

    monkeypatch.setattr(archive_module, "ZipFile", raise_os_error)
    with pytest.raises(EPUBError, match="Could not read EPUB"):
        Book.read(path)

    monkeypatch.setattr(Path, "is_file", lambda _: True)
    monkeypatch.setattr(Path, "stat", lambda _: (_ for _ in ()).throw(OSError()))
    with pytest.raises(EPUBError, match="Could not inspect EPUB"):
        Book.read(path)


def test_rejects_empty_and_excessive_archives_and_null_paths() -> None:
    with pytest.raises(EPUBError, match="empty"):
        archive_module._validate_archive([])
    with pytest.raises(EPUBError, match="more than"):
        archive_module._validate_archive(
            [ZipInfo(str(index)) for index in range(10_001)]
        )
    with pytest.raises(EPUBError, match="unsafe entry path"):
        archive_module._validate_member_name("name\x00suffix")
    oversized = ZipInfo("safe")
    oversized.file_size = 128 * 1024 * 1024 + 1
    with pytest.raises(EPUBError, match="expands beyond"):
        archive_module._validate_archive([oversized])


@pytest.mark.parametrize(
    ("entry_name", "message"),
    [
        ("../escape", "unsafe entry path"),
        ("/absolute", "unsafe entry path"),
        ("OEBPS\\chapter.xhtml", "unsafe entry path"),
    ],
)
def test_rejects_unsafe_member_paths(
    tmp_path: Path, entry_name: str, message: str
) -> None:
    path = tmp_path / "unsafe.epub"
    make_epub(path, entries={"mimetype": b"application/epub+zip", entry_name: b"data"})

    with pytest.raises(EPUBError, match=message):
        Book.read(path)


def test_rejects_duplicate_symlink_encrypted_and_bomb_members(tmp_path: Path) -> None:
    duplicate = tmp_path / "duplicate.epub"
    with ZipFile(duplicate, "w") as archive:
        archive.writestr("mimetype", b"application/epub+zip", ZIP_STORED)
        archive.writestr("same", b"one")
        archive.writestr("same", b"two")
    with pytest.raises(EPUBError, match="duplicate"):
        Book.read(duplicate)

    symlink = tmp_path / "symlink.epub"
    with ZipFile(symlink, "w") as archive:
        archive.writestr("mimetype", b"application/epub+zip", ZIP_STORED)
        info = ZipInfo("link")
        info.external_attr = stat.S_IFLNK << 16
        archive.writestr(info, b"target")
    with pytest.raises(EPUBError, match="symbolic link"):
        Book.read(symlink)

    encrypted = tmp_path / "encrypted.epub"
    with ZipFile(encrypted, "w") as archive:
        archive.writestr("mimetype", b"application/epub+zip", ZIP_STORED)
        archive.writestr("locked", b"data")
    encrypted_bytes = bytearray(encrypted.read_bytes())
    local_offset = encrypted_bytes.find(b"PK\x03\x04", 1)
    central_offset = encrypted_bytes.find(b"PK\x01\x02")
    encrypted_bytes[local_offset + 6] |= 1
    encrypted_bytes[central_offset + 8] |= 1
    encrypted.write_bytes(encrypted_bytes)
    with pytest.raises(EPUBError, match="encrypted"):
        Book.read(encrypted)

    bomb = tmp_path / "bomb.epub"
    with ZipFile(bomb, "w") as archive:
        archive.writestr("mimetype", b"application/epub+zip", ZIP_STORED)
        archive.writestr("small", b"a" * 10_000, ZIP_DEFLATED)
    with pytest.raises(EPUBError, match="compression ratio"):
        Book.read(bomb)


def test_rejects_unsupported_compression_before_reading(tmp_path: Path) -> None:
    path = tmp_path / "unsupported-method.epub"
    with ZipFile(path, "w") as archive:
        archive.writestr("mimetype", b"application/epub+zip", ZIP_STORED)
        archive.writestr("unsupported", b"content", ZIP_BZIP2)

    with pytest.raises(EPUBError, match="unsupported compression method"):
        Book.read(path)


def test_reads_members_in_bounded_chunks() -> None:
    class ChunkReader:
        def __init__(self) -> None:
            self.chunks = [b"first", b"second", b""]
            self.read_sizes: list[int] = []

        def __enter__(self) -> ChunkReader:
            return self

        def __exit__(
            self,
            exception_type: object,
            exception: object,
            traceback: object,
        ) -> None:
            return None

        def read(self, size: int = -1) -> bytes:
            self.read_sizes.append(size)
            return self.chunks.pop(0)

    class Archive:
        def __init__(self, reader: ChunkReader) -> None:
            self.reader = reader

        def open(self, _: ZipInfo) -> ChunkReader:
            return self.reader

    reader = ChunkReader()
    info = ZipInfo("chapter.xhtml")
    info.file_size = len(b"firstsecond")

    assert (
        archive_module._read_entry(cast(ZipFile, Archive(reader)), info)
        == b"firstsecond"
    )
    assert reader.read_sizes == [archive_module.READ_CHUNK_SIZE] * 3

    too_large_reader = ChunkReader()
    too_small = ZipInfo("chapter.xhtml")
    too_small.file_size = 1
    with pytest.raises(EPUBError, match="declared size"):
        archive_module._read_entry(cast(ZipFile, Archive(too_large_reader)), too_small)


def test_wraps_decompression_library_errors() -> None:
    class BrokenReader:
        def __enter__(self) -> BrokenReader:
            return self

        def __exit__(
            self,
            exception_type: object,
            exception: object,
            traceback: object,
        ) -> None:
            return None

        def read(self, _: int = -1) -> bytes:
            raise zlib.error("corrupt stream")

    class Archive:
        def open(self, _: ZipInfo) -> BrokenReader:
            return BrokenReader()

    with pytest.raises(EPUBError, match="could not be decompressed"):
        archive_module._read_entry(cast(ZipFile, Archive()), ZipInfo("chapter.xhtml"))


def test_requires_epub_structure_and_refuses_annotations(tmp_path: Path) -> None:
    invalid = tmp_path / "invalid.epub"
    make_epub(invalid, entries={"mimetype": b"application/epub+zip"})
    with pytest.raises(EPUBError, match="container file"):
        Book.read(invalid)

    annotated = tmp_path / "annotated.epub"
    entries = {
        "mimetype": b"application/epub+zip",
        CONTAINER_PATH: b"""<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>""",
        "OEBPS/book.opf": b"""<package xmlns="http://www.idpf.org/2007/opf" version="3.0"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:language>en</dc:language><dc:contributor>Glossleaf annotation engine</dc:contributor></metadata><manifest><item id="chapter" href="text/chapter.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="chapter"/></spine></package>""",
        "OEBPS/text/chapter.xhtml": b"<html xmlns='http://www.w3.org/1999/xhtml'><body><p>Hello.</p></body></html>",
    }
    make_epub(annotated, entries=entries)
    with pytest.raises(EPUBError, match="already annotated"):
        Book.read(annotated)

    protected = tmp_path / "protected.epub"
    make_epub(protected)
    with ZipFile(protected, "a") as archive:
        archive.writestr("META-INF/encryption.xml", b"<encryption/>")
    with pytest.raises(EPUBError, match="DRM"):
        Book.read(protected)


@pytest.mark.parametrize("font_media_type", ["application/x-font-truetype", "font/ttf"])
def test_accepts_only_declared_font_obfuscation(
    tmp_path: Path, font_media_type: str
) -> None:
    path = tmp_path / "font-obfuscation.epub"
    font = b"obfuscated font bytes"
    manifest = (
        '<item id="chapter" href="text/chapter.xhtml" '
        'media-type="application/xhtml+xml"/>'
        '<item id="font" href="fonts/one.ttf" '
        f'media-type="{font_media_type}"/>'
    )
    entries = {
        "mimetype": b"application/epub+zip",
        CONTAINER_PATH: b"""<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>""",
        "OEBPS/book.opf": package(manifest=manifest, version="2.0"),
        "OEBPS/text/chapter.xhtml": b"<html xmlns='http://www.w3.org/1999/xhtml'><body><p>Hello.</p></body></html>",
        "OEBPS/fonts/one.ttf": font,
        "META-INF/encryption.xml": b"""<encryption xmlns="http://www.w3.org/2001/04/xmlenc#"><EncryptedData><EncryptionMethod Algorithm="http://www.idpf.org/2008/embedding"/><CipherData><CipherReference URI="OEBPS/fonts/one.ttf"/></CipherData></EncryptedData></encryption>""",
    }
    make_epub(path, entries=entries)

    book = Book.read(path)

    assert book.entries["OEBPS/fonts/one.ttf"].data == font

    entries["META-INF/encryption.xml"] = entries["META-INF/encryption.xml"].replace(
        b"http://www.idpf.org/2008/embedding", b"urn:unsupported"
    )
    make_epub(path, entries=entries)
    with pytest.raises(EPUBError, match="DRM"):
        Book.read(path)

    entries["META-INF/encryption.xml"] = (
        b"""<encryption xmlns="http://www.w3.org/2001/04/xmlenc#"><EncryptedData><CipherData><CipherReference URI="OEBPS/fonts/one.ttf"/></CipherData></EncryptedData></encryption>"""
    )
    make_epub(path, entries=entries)
    with pytest.raises(EPUBError, match="DRM"):
        Book.read(path)

    entries["META-INF/encryption.xml"] = (
        b"""<encryption xmlns="http://www.w3.org/2001/04/xmlenc#"><EncryptedData><EncryptionMethod Algorithm="http://www.idpf.org/2008/embedding"/><CipherData><CipherReference URI="../font.ttf"/></CipherData></EncryptedData></encryption>"""
    )
    make_epub(path, entries=entries)
    with pytest.raises(EPUBError, match="DRM"):
        Book.read(path)


@pytest.mark.parametrize(
    ("package_xml", "message"),
    [
        (b"<package/>", "unsupported root"),
        (package(version="1.0"), "EPUB 2.0 or EPUB 3.0"),
        (package(metadata="<dc:language>fr</dc:language>"), "English"),
        (
            package(
                metadata="<dc:language>en</dc:language><meta property='rendition:layout'>pre-paginated</meta>"
            ),
            "fixed-layout",
        ),
        (
            package(
                manifest='<item id="chapter" href="text/chapter.xhtml" media-type="text/plain"/>'
            ),
            "non-XHTML",
        ),
        (
            package(manifest='<item id="chapter" media-type="application/xhtml+xml"/>'),
            "no href",
        ),
        (package(spine='<itemref idref="missing"/>'), "absent manifest"),
        (
            package(
                manifest='<item id="chapter" href="text/missing.xhtml" media-type="application/xhtml+xml"/>'
            ),
            "file is missing",
        ),
        (package(spine='<itemref idref="chapter" linear="no"/>'), "no XHTML spine"),
    ],
)
def test_rejects_unsupported_package_shapes(
    tmp_path: Path, package_xml: bytes, message: str
) -> None:
    path = tmp_path / "unsupported.epub"
    epub_with_package(path, package_xml)

    with pytest.raises(EPUBError, match=message):
        Book.read(path)


def test_reads_epub2_package(tmp_path: Path) -> None:
    path = tmp_path / "epub2.epub"
    epub_with_package(path, package(version="2.0"))

    assert Book.read(path).chapters == ("OEBPS/text/chapter.xhtml",)


def test_rejects_bad_mimetype_and_container(tmp_path: Path) -> None:
    compressed = tmp_path / "compressed.epub"
    with ZipFile(compressed, "w") as archive:
        archive.writestr("mimetype", b"application/epub+zip", ZIP_DEFLATED)
    with pytest.raises(EPUBError, match="first uncompressed"):
        Book.read(compressed)

    wrong = tmp_path / "wrong.epub"
    make_epub(wrong, entries={"mimetype": b"not-an-epub"})
    with pytest.raises(EPUBError, match="mimetype entry"):
        Book.read(wrong)

    foreign_container = tmp_path / "foreign-container.epub"
    make_epub(
        foreign_container,
        entries={
            "mimetype": b"application/epub+zip",
            CONTAINER_PATH: b"<container/>",
        },
    )
    with pytest.raises(EPUBError, match="container has an unsupported"):
        Book.read(foreign_container)


def test_requires_supported_rootfile_and_allows_spine_fragment(tmp_path: Path) -> None:
    unsupported_rootfile = tmp_path / "rootfile.epub"
    make_epub(
        unsupported_rootfile,
        entries={
            "mimetype": b"application/epub+zip",
            CONTAINER_PATH: b"""<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/book.opf" media-type="text/plain"/></rootfiles></container>""",
        },
    )
    with pytest.raises(EPUBError, match="no supported package"):
        Book.read(unsupported_rootfile)

    fragment = tmp_path / "fragment.epub"
    epub_with_package(
        fragment,
        package(
            manifest='<item id="chapter" href="text/chapter.xhtml#start" media-type="application/xhtml+xml"/>'
        ),
    )
    assert Book.read(fragment).chapters == ("OEBPS/text/chapter.xhtml",)


def test_skips_navigation_item_in_spine(tmp_path: Path) -> None:
    path = tmp_path / "nav.epub"
    epub_with_package(
        path,
        package(
            manifest=(
                '<item id="nav" href="text/chapter.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
                '<item id="chapter" href="text/chapter.xhtml" media-type="application/xhtml+xml"/>'
            ),
            spine='<itemref idref="nav"/><itemref idref="chapter"/>',
        ),
    )
    assert Book.read(path).chapters == ("OEBPS/text/chapter.xhtml",)


def test_rejects_incomplete_rootfile_and_remote_manifest_href(tmp_path: Path) -> None:
    incomplete = tmp_path / "incomplete.epub"
    make_epub(
        incomplete,
        entries={
            "mimetype": b"application/epub+zip",
            CONTAINER_PATH: b"""<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile media-type="application/oebps-package+xml"/></rootfiles></container>""",
        },
    )
    with pytest.raises(EPUBError, match="no supported package"):
        Book.read(incomplete)

    missing_package = tmp_path / "missing-package.epub"
    make_epub(
        missing_package,
        entries={
            "mimetype": b"application/epub+zip",
            CONTAINER_PATH: b"""<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/missing.opf" media-type="application/oebps-package+xml"/></rootfiles></container>""",
        },
    )
    with pytest.raises(EPUBError, match="package file is missing"):
        Book.read(missing_package)

    remote = tmp_path / "remote.epub"
    epub_with_package(
        remote,
        package(
            manifest='<item id="chapter" href="https://bad.example/chapter.xhtml" media-type="application/xhtml+xml"/>'
        ),
    )
    with pytest.raises(EPUBError, match="unsupported href"):
        Book.read(remote)


@pytest.mark.parametrize(
    ("xml", "message"),
    [
        (b"<not-html/>", "not rooted"),
        (b"<html>", "Malformed XML"),
    ],
)
def test_parse_xhtml_rejects_unsafe_or_invalid_documents(
    xml: bytes, message: str
) -> None:
    with pytest.raises(EPUBError, match=message):
        parse_xhtml(xml, entry_name="chapter.xhtml")


def test_allows_bare_doctype_and_rejects_external_or_internal_entities() -> None:
    bare = b"<!DOCTYPE html><html xmlns='http://www.w3.org/1999/xhtml'><body/></html>"
    assert str(parse_xhtml(bare, entry_name="chapter.xhtml").tag).endswith("html")

    external = b"<!DOCTYPE html SYSTEM 'https://bad.example/dtd'><html xmlns='http://www.w3.org/1999/xhtml'/>"
    with pytest.raises(EPUBError, match="external subsets"):
        parse_xhtml(external, entry_name="chapter.xhtml")

    entity = b"<!DOCTYPE html [<!ENTITY label 'unsafe'>]><html xmlns='http://www.w3.org/1999/xhtml'><body>&label;</body></html>"
    with pytest.raises(EPUBError, match="entity declarations"):
        parse_xhtml(entity, entry_name="chapter.xhtml")


def test_parse_xhtml_rejects_scripts_and_external_resources() -> None:
    with pytest.raises(EPUBError, match="scripts"):
        parse_xhtml(
            b"<html xmlns='http://www.w3.org/1999/xhtml'><script/></html>",
            entry_name="chapter.xhtml",
        )
    with pytest.raises(EPUBError, match="event handlers"):
        parse_xhtml(
            b"<html xmlns='http://www.w3.org/1999/xhtml'><p onclick='run()'/></html>",
            entry_name="chapter.xhtml",
        )
    with pytest.raises(EPUBError, match="active URI"):
        parse_xhtml(
            b"<html xmlns='http://www.w3.org/1999/xhtml'><a href='javascript:run()'/></html>",
            entry_name="chapter.xhtml",
        )


def test_parse_xhtml_preserves_comments_and_processing_instructions() -> None:
    source = b"<html xmlns='http://www.w3.org/1999/xhtml'><!--note--><?keep value?><body><p>Hello.</p></body></html>"

    document = parse_xhtml(source, entry_name="chapter.xhtml")

    assert document.xpath("count(//comment())") == 1
    assert document.xpath("count(//processing-instruction())") == 1


def test_preserves_external_reader_links_and_decodes_manifest_paths(
    tmp_path: Path,
) -> None:
    path = tmp_path / "encoded-path.epub"
    entries = {
        "mimetype": b"application/epub+zip",
        CONTAINER_PATH: b"""<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>""",
        "OEBPS/book.opf": package(
            manifest='<item id="chapter" href="text/chapter%20file.xhtml" media-type="application/xhtml+xml"/>'
        ),
        "OEBPS/text/chapter file.xhtml": b"<html xmlns='http://www.w3.org/1999/xhtml'><body><a href='https://example.com'>Read more</a></body></html>",
    }
    make_epub(path, entries=entries)

    assert Book.read(path).chapters == ("OEBPS/text/chapter file.xhtml",)
    with pytest.raises(EPUBError, match="external resource"):
        parse_xhtml(
            b"<html xmlns='http://www.w3.org/1999/xhtml'><link href='//bad.example/style'/></html>",
            entry_name="chapter.xhtml",
        )


def test_ignores_directory_entries_and_safe_xhtml_attributes(tmp_path: Path) -> None:
    path = tmp_path / "directory.epub"
    entries = {
        "mimetype": b"application/epub+zip",
        CONTAINER_PATH: b"""<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>""",
        "OEBPS/text/": b"",
        "OEBPS/book.opf": package(),
        "OEBPS/text/chapter.xhtml": b"<html xmlns='http://www.w3.org/1999/xhtml'><body><p title='hint'>Hello.</p></body></html>",
    }
    make_epub(path, entries=entries)

    assert "OEBPS/text/" not in Book.read(path).entries


def test_parse_xml_is_available_for_package_edits() -> None:
    assert parse_xml(b"<package/>", entry_name="book.opf").tag == "package"


def test_rejects_epub_bundle_file_modified_after_inspection(tmp_path: Path) -> None:
    member = tmp_path / "chapter.xhtml"
    member.write_text("original")
    expected = member.stat()
    member.write_text("changed length")
    directory_fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with pytest.raises(EPUBError, match="member changed during reading"):
            archive_module._read_bundle_file(directory_fd, member.name, expected)
    finally:
        os.close(directory_fd)
