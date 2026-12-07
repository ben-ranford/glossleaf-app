"""Read the safe, reflowable EPUB subset accepted by Glossleaf.

This module deliberately owns archive validation.  Callers receive immutable
metadata and the original member bytes, which lets a later writer retain member
order and attributes instead of rebuilding a publication from its visible text.
"""

from __future__ import annotations

import os
import posixpath
import stat
import time
import zlib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final
from urllib.parse import unquote
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile, ZipInfo

from lxml import etree

CONTAINER_PATH: Final = "META-INF/container.xml"
MIMETYPE: Final = "application/epub+zip"
OPF_MEDIA_TYPE: Final = "application/oebps-package+xml"
XHTML_MEDIA_TYPE: Final = "application/xhtml+xml"
FONT_MEDIA_TYPES: Final = frozenset(
    {
        "application/font-sfnt",
        "application/font-woff",
        "font/otf",
        "font/ttf",
        "font/woff",
        "font/woff2",
        "application/vnd.ms-opentype",
        "application/x-font-opentype",
        "application/x-font-truetype",
    }
)
FONT_OBFUSCATION_ALGORITHMS: Final = frozenset(
    {
        "http://www.idpf.org/2008/embedding",
        "http://ns.adobe.com/pdf/enc#RC",
    }
)
CONTAINER_NS: Final = "urn:oasis:names:tc:opendocument:xmlns:container"
OPF_NS: Final = "http://www.idpf.org/2007/opf"
DC_NS: Final = "http://purl.org/dc/elements/1.1/"
MAX_ENTRIES: Final = 10_000
MAX_ARCHIVE_BYTES: Final = 64 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES: Final = 128 * 1024 * 1024
MAX_COMPRESSION_RATIO: Final = 100
READ_CHUNK_SIZE: Final = 64 * 1024
SUPPORTED_COMPRESSION_METHODS: Final = frozenset({ZIP_STORED, ZIP_DEFLATED})


class EPUBError(ValueError):
    """An EPUB is malformed, unsafe, unsupported, or already annotated."""


@dataclass(frozen=True)
class ArchiveEntry:
    """A member's source bytes and ZIP metadata in source order."""

    data: bytes
    info: ZipInfo


@dataclass(frozen=True)
class Book:
    """A validated publication with source-order entries and spine XHTML paths."""

    path: Path
    entries: dict[str, ArchiveEntry]
    chapters: tuple[str, ...]
    package_path: str
    languages: tuple[str, ...] = ()

    @classmethod
    def read(
        cls, path: Path, *, annotated: bool = False, pronunciation: bool = False
    ) -> Book:
        """Validate and load a reflowable EPUB without extracting it to disk."""
        source = Path(path)
        try:
            bundle = source.is_dir()
        except OSError as error:
            raise EPUBError(f"Could not inspect EPUB input: {source}") from error
        if bundle:
            entries, infos = _read_bundle(source)
        else:
            entries, infos = _read_archive(source)

        _validate_mimetype(entries, infos)
        package_path = _find_package_path(entries)
        _validate_font_obfuscation(entries, package_path)
        chapters, languages = _find_spine_chapters(
            entries, package_path, annotated=annotated, pronunciation=pronunciation
        )
        return cls(source, entries, chapters, package_path, languages)


def _read_archive(source: Path) -> tuple[dict[str, ArchiveEntry], list[ZipInfo]]:
    """Read the existing ZIP EPUB path without changing its validation rules."""
    try:
        if not source.is_file():
            raise EPUBError(f"EPUB input is not a regular file: {source}")
        if source.stat().st_size > MAX_ARCHIVE_BYTES:
            raise EPUBError("EPUB archive exceeds the supported compressed size limit")
    except OSError as error:
        raise EPUBError(f"Could not inspect EPUB input: {source}") from error

    try:
        with ZipFile(source) as archive:
            infos = archive.infolist()
            _validate_archive(infos)
            entries = {}
            for info in infos:
                if not info.is_dir():
                    entries[info.filename] = ArchiveEntry(
                        _read_entry(archive, info), info
                    )
    except BadZipFile as error:
        raise EPUBError("EPUB input is not a valid ZIP archive") from error
    except OSError as error:
        raise EPUBError(f"Could not read EPUB input: {source}") from error
    return entries, infos


def _read_bundle(source: Path) -> tuple[dict[str, ArchiveEntry], list[ZipInfo]]:
    """Read a directory EPUB through regular files only, with archive limits."""
    try:
        if source.is_symlink() or not source.is_dir():
            raise EPUBError(f"EPUB bundle is not a real directory: {source}")
    except OSError as error:
        raise EPUBError(f"Could not inspect EPUB bundle: {source}") from error

    files: list[tuple[str, bytes, os.stat_result]] = []
    nodes = 0
    total_size = 0
    try:
        for directory, directories, filenames, directory_fd in os.fwalk(
            source, follow_symlinks=False, onerror=_raise_bundle_walk_error
        ):
            nodes += len(directories) + len(filenames)
            if nodes > MAX_ENTRIES:
                raise EPUBError(f"EPUB bundle has more than {MAX_ENTRIES} entries")
            relative_directory = Path(directory).relative_to(source)
            for child_name in directories:
                status = os.stat(child_name, dir_fd=directory_fd, follow_symlinks=False)
                if stat.S_ISLNK(status.st_mode):
                    raise EPUBError(
                        f"EPUB bundle contains a symbolic link: {child_name}"
                    )
                if not stat.S_ISDIR(status.st_mode):
                    raise EPUBError(
                        f"EPUB bundle contains a non-directory: {child_name}"
                    )
            for child_name in filenames:
                status = os.stat(child_name, dir_fd=directory_fd, follow_symlinks=False)
                if stat.S_ISLNK(status.st_mode):
                    raise EPUBError(
                        f"EPUB bundle contains a symbolic link: {child_name}"
                    )
                if not stat.S_ISREG(status.st_mode):
                    raise EPUBError(
                        f"EPUB bundle contains a non-regular file: {child_name}"
                    )
                name = (relative_directory / child_name).as_posix()
                _validate_member_name(name)
                total_size += status.st_size
                if total_size > MAX_UNCOMPRESSED_BYTES:
                    raise EPUBError(
                        "EPUB bundle expands beyond the supported size limit"
                    )
                data = _read_bundle_file(directory_fd, child_name, status)
                files.append((name, data, status))
    except (OSError, RecursionError) as error:
        raise EPUBError(f"Could not read EPUB bundle: {source}") from error

    if not files:
        raise EPUBError("EPUB bundle is empty")
    ordered = sorted(files, key=lambda item: (item[0] != "mimetype", item[0]))
    entries: dict[str, ArchiveEntry] = {}
    infos: list[ZipInfo] = []
    for name, data, status in ordered:
        info = _bundle_info(name, status)
        infos.append(info)
        entries[name] = ArchiveEntry(data, info)
    return entries, infos


def _bundle_info(name: str, status: os.stat_result) -> ZipInfo:
    """Create safe ZIP metadata so a directory EPUB publishes as a normal EPUB."""
    timestamp = time.localtime(status.st_mtime)
    date_time = (
        min(max(timestamp.tm_year, 1980), 2107),
        timestamp.tm_mon,
        timestamp.tm_mday,
        timestamp.tm_hour,
        timestamp.tm_min,
        timestamp.tm_sec,
    )
    info = ZipInfo(name, date_time)
    info.compress_type = ZIP_STORED if name == "mimetype" else ZIP_DEFLATED
    info.external_attr = (stat.S_IFREG | stat.S_IMODE(status.st_mode)) << 16
    return info


def _raise_bundle_walk_error(error: OSError) -> None:
    """Make directory traversal failures fail the complete EPUB read."""
    raise error


def _read_bundle_file(directory_fd: int, name: str, expected: os.stat_result) -> bytes:
    """Read one checked regular file without following a replacement symlink."""
    try:
        descriptor = os.open(
            name,
            os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW,
            dir_fd=directory_fd,
        )
        with os.fdopen(descriptor, "rb", closefd=True) as member:
            actual = os.fstat(member.fileno())
            if (
                not stat.S_ISREG(actual.st_mode)
                or actual.st_ino != expected.st_ino
                or actual.st_dev != expected.st_dev
                or actual.st_size != expected.st_size
            ):
                raise EPUBError(f"EPUB bundle member changed during reading: {name}")
            chunks: list[bytes] = []
            size = 0
            while chunk := member.read(READ_CHUNK_SIZE):
                size += len(chunk)
                if size > expected.st_size or size > MAX_UNCOMPRESSED_BYTES:
                    raise EPUBError(
                        f"EPUB bundle member exceeds its declared size: {name}"
                    )
                chunks.append(chunk)
            if size != expected.st_size:
                raise EPUBError(f"EPUB bundle member changed during reading: {name}")
    except EPUBError:
        raise
    except OSError as error:
        raise EPUBError(f"Could not read EPUB bundle member: {name}") from error
    return b"".join(chunks)


def parse_xml(data: bytes, *, entry_name: str) -> etree._Element:
    """Parse XML with entities, DTDs, and network access disabled."""
    parser = etree.XMLParser(
        resolve_entities=False,
        load_dtd=False,
        no_network=True,
        remove_blank_text=False,
        huge_tree=False,
    )
    try:
        document = etree.fromstring(data, parser=parser)
    except etree.XMLSyntaxError as error:
        raise EPUBError(f"Malformed XML in {entry_name}: {error.msg}") from error
    docinfo = document.getroottree().docinfo
    if docinfo.system_url or docinfo.public_id:
        raise EPUBError(f"XML external subsets are not allowed: {entry_name}")
    if any(isinstance(element, etree._Entity) for element in document.iter()):
        raise EPUBError(f"XML entity declarations are not allowed: {entry_name}")
    return document


def parse_xhtml(data: bytes, *, entry_name: str) -> etree._Element:
    """Parse a safe XHTML chapter and reject executable or remote resources."""
    document = parse_xml(data, entry_name=entry_name)
    name = etree.QName(document)
    if name.namespace != "http://www.w3.org/1999/xhtml" or name.localname != "html":
        raise EPUBError(f"XHTML entry is not rooted by html: {entry_name}")
    _validate_xhtml_resources(document, entry_name)
    return document


def _validate_archive(infos: list[ZipInfo]) -> None:
    if not infos:
        raise EPUBError("EPUB archive is empty")
    if len(infos) > MAX_ENTRIES:
        raise EPUBError(f"EPUB archive has more than {MAX_ENTRIES} entries")

    names: set[str] = set()
    total_size = 0
    for info in infos:
        _validate_member_name(info.filename)
        if info.filename in names:
            raise EPUBError(f"EPUB archive contains a duplicate entry: {info.filename}")
        names.add(info.filename)
        if stat.S_IFMT(info.external_attr >> 16) == stat.S_IFLNK:
            raise EPUBError(f"EPUB archive contains a symbolic link: {info.filename}")
        if info.flag_bits & 0x1:
            raise EPUBError(f"EPUB archive contains encrypted content: {info.filename}")
        if info.compress_type not in SUPPORTED_COMPRESSION_METHODS:
            raise EPUBError(
                f"EPUB archive uses an unsupported compression method: {info.filename}"
            )
        if (
            info.compress_size
            and info.file_size / info.compress_size > MAX_COMPRESSION_RATIO
        ):
            raise EPUBError(
                f"EPUB archive entry has an unsafe compression ratio: {info.filename}"
            )
        total_size += info.file_size
        if total_size > MAX_UNCOMPRESSED_BYTES:
            raise EPUBError("EPUB archive expands beyond the supported size limit")


def _read_entry(archive: ZipFile, info: ZipInfo) -> bytes:
    """Read one validated member in bounded chunks.

    ZIP metadata is untrusted, so the observed output count is checked as well
    as the central-directory limits applied before this function is called.
    """
    chunks: list[bytes] = []
    size = 0
    try:
        with archive.open(info) as member:
            while chunk := member.read(READ_CHUNK_SIZE):
                size += len(chunk)
                if size > info.file_size or size > MAX_UNCOMPRESSED_BYTES:
                    raise EPUBError(
                        "EPUB archive entry expands beyond its declared size: "
                        f"{info.filename}"
                    )
                chunks.append(chunk)
    except (BadZipFile, EOFError, OSError, RuntimeError, zlib.error) as error:
        raise EPUBError(
            f"EPUB archive member could not be decompressed: {info.filename}"
        ) from error
    return b"".join(chunks)


def _validate_member_name(name: str) -> None:
    candidate = PurePosixPath(name)
    if (
        not name
        or "\x00" in name
        or "\\" in name
        or candidate.is_absolute()
        or ".." in candidate.parts
    ):
        raise EPUBError(f"EPUB archive contains an unsafe entry path: {name!r}")


def _validate_mimetype(entries: dict[str, ArchiveEntry], infos: list[ZipInfo]) -> None:
    first = infos[0]
    if first.filename != "mimetype" or first.compress_type != ZIP_STORED:
        raise EPUBError("EPUB mimetype must be the first uncompressed archive entry")
    mimetype = entries.get("mimetype")
    if mimetype is None or mimetype.data != MIMETYPE.encode("ascii"):
        raise EPUBError("EPUB mimetype entry is missing or invalid")


def _find_package_path(entries: dict[str, ArchiveEntry]) -> str:
    container = entries.get(CONTAINER_PATH)
    if container is None:
        raise EPUBError("EPUB container file is missing")
    root = parse_xml(container.data, entry_name=CONTAINER_PATH)
    if etree.QName(root).namespace != CONTAINER_NS:
        raise EPUBError("EPUB container has an unsupported namespace")
    rootfiles = root.xpath(
        ".//container:rootfile",
        namespaces={"container": CONTAINER_NS},
    )
    for rootfile in rootfiles:
        package_path = rootfile.get("full-path")
        media_type = rootfile.get("media-type")
        if package_path and media_type == OPF_MEDIA_TYPE:
            _validate_member_name(package_path)
            if package_path not in entries:
                raise EPUBError(f"EPUB package file is missing: {package_path}")
            return str(package_path)
    raise EPUBError("EPUB container has no supported package rootfile")


def _find_spine_chapters(
    entries: dict[str, ArchiveEntry],
    package_path: str,
    *,
    annotated: bool,
    pronunciation: bool,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    package = parse_xml(entries[package_path].data, entry_name=package_path)
    package_name = etree.QName(package)
    if package_name.namespace != OPF_NS or package_name.localname != "package":
        raise EPUBError("EPUB package has an unsupported root element")
    if package.get("version") not in {"2.0", "3.0"}:
        raise EPUBError("EPUB package must use EPUB 2.0 or EPUB 3.0")
    languages = tuple(
        language.strip()
        for language in package.xpath(".//dc:language/text()", namespaces={"dc": DC_NS})
    )
    if not pronunciation and not any(
        language.lower().split("-", maxsplit=1)[0] == "en" for language in languages
    ):
        raise EPUBError("EPUB must declare English as a publication language")
    layouts = package.xpath(
        ".//opf:meta[@property='rendition:layout']/text()",
        namespaces={"opf": OPF_NS},
    )
    if any(layout.strip().lower() in {"pre-paginated", "fixed"} for layout in layouts):
        raise EPUBError("EPUB fixed-layout publications are unsupported")
    contributors = package.xpath(".//dc:contributor/text()", namespaces={"dc": DC_NS})
    markers = sum(
        text.strip() == "Glossleaf annotation engine" for text in contributors
    )
    if annotated and (markers != 1 or package.get("version") != "3.0"):
        raise EPUBError("The previous edition must be an EPUB 3 annotated by Glossleaf")
    if not annotated and markers:
        raise EPUBError("EPUB was already annotated by Glossleaf")

    manifest = {
        item.get("id"): item
        for item in package.xpath(
            ".//opf:manifest/opf:item", namespaces={"opf": OPF_NS}
        )
        if item.get("id")
    }
    for item in manifest.values():
        href = item.get("href")
        if not href:
            raise EPUBError("EPUB manifest item has no href")
        resource_path = _resolve_href(package_path, href)
        if resource_path not in entries:
            raise EPUBError(f"EPUB manifest file is missing: {resource_path}")
    chapters: list[str] = []
    for itemref in package.xpath(
        ".//opf:spine/opf:itemref", namespaces={"opf": OPF_NS}
    ):
        if itemref.get("linear", "yes").lower() == "no":
            continue
        item = manifest.get(itemref.get("idref"))
        if item is None:
            raise EPUBError("EPUB spine references an absent manifest item")
        if item.get("media-type") != XHTML_MEDIA_TYPE:
            raise EPUBError("EPUB spine contains unsupported non-XHTML content")
        if "nav" in item.get("properties", "").split():
            continue
        href = item.get("href")
        assert href is not None
        chapter_path = _resolve_href(package_path, href)
        parse_xhtml(entries[chapter_path].data, entry_name=chapter_path)
        chapters.append(chapter_path)
    if not chapters:
        raise EPUBError("EPUB package has no XHTML spine chapters")
    return tuple(chapters), languages


def _validate_font_obfuscation(
    entries: dict[str, ArchiveEntry], package_path: str
) -> None:
    """Permit only declared, standard font obfuscation resources."""
    encryption = entries.get("META-INF/encryption.xml")
    if encryption is None:
        return
    package = parse_xml(entries[package_path].data, entry_name=package_path)
    manifest_resources = {
        _resolve_href(package_path, item.get("href")): item.get("media-type")
        for item in package.xpath(
            ".//opf:manifest/opf:item", namespaces={"opf": OPF_NS}
        )
        if item.get("href")
    }
    root = parse_xml(encryption.data, entry_name="META-INF/encryption.xml")
    encrypted_data = root.xpath("./*[local-name()='EncryptedData']")
    if not encrypted_data:
        raise EPUBError("EPUB contains DRM or encrypted resources")
    encrypted_paths: set[str] = set()
    for resource in encrypted_data:
        algorithms = resource.xpath("./*[local-name()='EncryptionMethod']/@Algorithm")
        uris = resource.xpath(".//*[local-name()='CipherReference']/@URI")
        if len(algorithms) != 1 or len(uris) != 1:
            raise EPUBError("EPUB contains DRM or encrypted resources")
        algorithm = algorithms[0]
        uri = unquote(uris[0])
        try:
            _validate_member_name(uri)
        except EPUBError as error:
            raise EPUBError("EPUB contains DRM or encrypted resources") from error
        if (
            algorithm not in FONT_OBFUSCATION_ALGORITHMS
            or uri in encrypted_paths
            or manifest_resources.get(uri) not in FONT_MEDIA_TYPES
        ):
            raise EPUBError("EPUB contains DRM or encrypted resources")
        encrypted_paths.add(uri)


def _resolve_href(package_path: str, href: str) -> str:
    if "#" in href:
        href = href.split("#", maxsplit=1)[0]
    if not href or ":" in href or href.startswith("/"):
        raise EPUBError(f"EPUB manifest has an unsupported href: {href!r}")
    path = posixpath.normpath(
        posixpath.join(posixpath.dirname(package_path), unquote(href))
    )
    _validate_member_name(path)
    return path


def _validate_xhtml_resources(document: etree._Element, entry_name: str) -> None:
    for element in document.iter():
        if not isinstance(element.tag, str):
            continue
        name = etree.QName(element).localname.lower()
        if name == "script":
            raise EPUBError(f"XHTML scripts are unsupported: {entry_name}")
        for attribute, value in element.attrib.items():
            attribute_name = etree.QName(attribute).localname.lower()
            if attribute_name.startswith("on"):
                raise EPUBError(f"XHTML event handlers are unsupported: {entry_name}")
            if attribute_name in {
                "href",
                "src",
                "poster",
                "data",
                "action",
                "formaction",
            }:
                _reject_active_uri(value, entry_name)
        if name == "link":
            _reject_remote_resource(element.get("href"), entry_name)
        for attribute in ("src", "poster", "data"):
            _reject_remote_resource(element.get(attribute), entry_name)


def _reject_remote_resource(value: str | None, entry_name: str) -> None:
    if value and ("://" in value or value.startswith("//")):
        raise EPUBError(f"XHTML has an external resource: {entry_name}")


def _reject_active_uri(value: str, entry_name: str) -> None:
    if value.lstrip().lower().startswith(("javascript:", "vbscript:")):
        raise EPUBError(f"XHTML has an active URI: {entry_name}")
