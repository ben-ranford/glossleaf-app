"""Bounded, local Chaptarr webhook receiver for offline EPUB annotation."""

from __future__ import annotations

import argparse
import base64
import hmac
import json
import os
import socket
import stat
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager, suppress
from ctypes import c_void_p, create_unicode_buffer
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import import_module
from ipaddress import IPv4Address
from pathlib import Path, PurePosixPath, PureWindowsPath
from socketserver import TCPServer
from tempfile import NamedTemporaryFile
from typing import Any, cast

from glossleaf.archive import MAX_ARCHIVE_BYTES, Book
from glossleaf.cli import publish
from glossleaf.render import apply_plan, plan_book
from glossleaf.selection import Profile, load_profile

BODY_LIMIT = 64 * 1024
FILE_LIMIT = 32
BOOK_LIMIT = 4
EVENT_SECONDS = 85.0


class RequestError(ValueError):
    """A safe client-facing webhook error."""

    def __init__(self, status: int) -> None:
        super().__init__()
        self.status = status


@dataclass(frozen=True)
class Settings:
    input_root: Path
    output_root: Path
    prefix: PurePosixPath
    password: str = field(repr=False)
    profile: Profile


def _directory(value: str | None, name: str) -> Path:
    if not value:
        raise ValueError(f"{name} is required.")
    raw = Path(value)
    if raw.is_symlink() or _reparse(os.lstat(raw)):
        raise ValueError(f"{name} must be an existing real directory.")
    path = raw.resolve(strict=True)
    if not path.is_dir():
        raise ValueError(f"{name} must be an existing real directory.")
    return path


def _reparse(status: os.stat_result) -> bool:
    return bool(
        getattr(status, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def _prefix(value: str) -> PurePosixPath:
    if not value.startswith("/") or value == "/":
        raise ValueError(
            "GLOSSLEAF_CHAPTARR_PATH_PREFIX must be an absolute directory."
        )
    parts = value.split("/")[1:]
    if not parts or any(
        not part
        or part in {".", ".."}
        or ":" in part
        or part.endswith((".", " "))
        or PureWindowsPath(part).is_reserved()
        or any(ord(character) < 32 for character in part)
        for part in parts
    ):
        raise ValueError("GLOSSLEAF_CHAPTARR_PATH_PREFIX is unsafe.")
    return PurePosixPath(value)


def settings_from_environment(environment: dict[str, str] | None = None) -> Settings:
    """Read operator configuration once, before serving any requests."""
    env = os.environ if environment is None else environment
    password = env.get("GLOSSLEAF_CHAPTARR_PASSWORD", "")
    if not password or not password.isascii() or not password.isprintable():
        raise ValueError("GLOSSLEAF_CHAPTARR_PASSWORD must be printable ASCII.")
    input_root = _directory(env.get("GLOSSLEAF_CHAPTARR_INPUT_ROOT"), "INPUT_ROOT")
    output_root = _directory(env.get("GLOSSLEAF_CHAPTARR_OUTPUT_ROOT"), "OUTPUT_ROOT")
    if (
        input_root == output_root
        or input_root.is_relative_to(output_root)
        or output_root.is_relative_to(input_root)
    ):
        raise ValueError("INPUT_ROOT and OUTPUT_ROOT must be disjoint.")
    profile_path = env.get("GLOSSLEAF_CHAPTARR_PROFILE")
    profile = load_profile(Path(profile_path)) if profile_path else Profile()
    if profile.advanced is not None and profile.advanced.enabled:
        raise ValueError("Chaptarr only permits offline profiles.")
    return Settings(
        input_root,
        output_root,
        _prefix(env.get("GLOSSLEAF_CHAPTARR_PATH_PREFIX", "/ebooks")),
        password,
        profile,
    )


def _safe_relative(raw: object, prefix: PurePosixPath) -> Path | None:
    if (
        not isinstance(raw, str)
        or not raw.startswith("/")
        or "\\" in raw
        or "\x00" in raw
    ):
        raise RequestError(400)
    parts = raw.split("/")[1:]
    if any(
        not part
        or part in {".", ".."}
        or ":" in part
        or part.endswith((".", " "))
        or PureWindowsPath(part).is_reserved()
        or any(ord(character) < 32 for character in part)
        for part in parts
    ):
        raise RequestError(400)
    path = PurePosixPath(raw)
    try:
        relative = path.relative_to(prefix)
    except ValueError as exc:
        raise RequestError(400) from exc
    if not relative.parts:
        raise RequestError(400)
    return Path(*relative.parts) if path.suffix.lower() == ".epub" else None


def _real_components(root: Path, relative: Path, *, create: bool = False) -> Path:
    current = root
    for part in relative.parts:
        current /= part
        try:
            mode = os.lstat(current).st_mode
        except FileNotFoundError:
            if not create:
                raise
            current.mkdir(mode=0o700)
            mode = os.lstat(current).st_mode
        if stat.S_ISLNK(mode) or _reparse(os.lstat(current)) or not stat.S_ISDIR(mode):
            raise OSError("unsafe directory")
    return current


def _identity(status: os.stat_result) -> tuple[int, int, int, int]:
    return (status.st_dev, status.st_ino, status.st_size, status.st_mtime_ns)


# Windows file descriptors cannot be used as directory-relative open anchors.
_DIR_FD_SOURCE = os.name != "nt"


@contextmanager
def _source_parent(root: Path, relative: Path) -> Iterator[int | None]:
    if not _DIR_FD_SOURCE:
        _real_components(root, relative)
        yield None
        return

    # The configured root is absolute and resolved. Walk from the filesystem
    # root so a replacement of any ancestor cannot redirect the leaf open.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open(root.anchor, flags)
    try:
        for part in (*root.parts[1:], *relative.parts):
            previous = parent
            parent = os.open(part, flags, dir_fd=previous)
            os.close(previous)
        yield parent
    finally:
        os.close(parent)


def _windows_file_path(descriptor: int) -> PureWindowsPath:
    msvcrt = import_module("msvcrt")
    ctypes = import_module("ctypes")
    handle = c_void_p(msvcrt.get_osfhandle(descriptor))
    buffer = create_unicode_buffer(32768)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    length = kernel.GetFinalPathNameByHandleW(handle, buffer, len(buffer), 0)
    if not 0 < length < len(buffer):
        raise OSError("could not verify source location")
    return _normalized_windows_path(buffer.value)


def _normalized_windows_path(path: str) -> PureWindowsPath:
    unc_prefix = "\\\\?\\UNC\\"
    if path.startswith(unc_prefix):
        path = "\\\\" + path[len(unc_prefix) :]
    return PureWindowsPath(path.removeprefix("\\\\?\\"))


@contextmanager
def _verified_source(root: Path, relative: Path) -> Iterator[int]:
    source = root / relative
    with _source_parent(root, relative.parent) as parent:
        leaf = source if parent is None else Path(relative.name)
        before = os.lstat(leaf, dir_fd=parent)
        if (
            not stat.S_ISREG(before.st_mode)
            or _reparse(before)
            or before.st_size > MAX_ARCHIVE_BYTES
        ):
            raise OSError("unsafe source")
        flags = (
            os.O_RDONLY
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_BINARY", 0)
        )
        descriptor = os.open(leaf, flags, dir_fd=parent)
        try:
            held = os.fstat(descriptor)
            if not stat.S_ISREG(held.st_mode) or _identity(before) != _identity(held):
                raise OSError("changed source")
            if parent is None:
                actual = _windows_file_path(descriptor)
                expected = _normalized_windows_path(str(source))
                # Windows directories can enable case-sensitive names.
                if actual.parts != expected.parts:
                    raise OSError("unsafe source")
            yield descriptor
            if _identity(before) != _identity(os.fstat(descriptor)) or _identity(
                before
            ) != _identity(os.lstat(leaf, dir_fd=parent)):
                raise OSError("changed source")
        finally:
            os.close(descriptor)


def _stage_source(settings: Settings, relative: Path) -> Path:
    """Copy a verified, held regular source file to the private output tree."""
    staged: Path | None = None
    try:
        with (
            _verified_source(settings.input_root, relative) as descriptor,
            NamedTemporaryFile(
                prefix=".glossleaf-chaptarr-",
                suffix=".epub",
                dir=settings.output_root,
                delete=False,
            ) as temporary,
        ):
            staged = Path(temporary.name)
            total = 0
            while True:
                chunk = os.read(descriptor, 64 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_ARCHIVE_BYTES:
                    raise OSError("source too large")
                temporary.write(chunk)
            temporary.flush()
            os.fsync(temporary.fileno())
        return staged
    except BaseException:
        if staged is not None:
            staged.unlink(missing_ok=True)
        raise


class ChaptarrServer(ThreadingHTTPServer):
    daemon_threads = False
    max_connections = 8

    def __init__(self, bind: str, port: int, settings: Settings) -> None:
        self.settings = settings
        self.conversions = threading.Lock()
        self._connections = threading.BoundedSemaphore(self.max_connections)
        super().__init__((bind, port), ChaptarrRequest)

    def server_bind(self) -> None:
        """Bind without reverse DNS, which can block offline startup."""
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.socket.getsockname()

    def process_request(
        self,
        request: socket.socket | tuple[bytes, socket.socket],
        client_address: tuple[str, int],
    ) -> None:
        if not self._connections.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._connections.release()
            raise

    def process_request_thread(
        self,
        request: socket.socket | tuple[bytes, socket.socket],
        client_address: tuple[str, int],
    ) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._connections.release()


class ChaptarrRequest(BaseHTTPRequestHandler):
    server: ChaptarrServer
    timeout = 20
    read_timeout = 20.0

    def handle_one_request(self) -> None:
        self._read_deadline = time.perf_counter() + self.read_timeout
        self._read_timer = threading.Timer(self.read_timeout, self._interrupt_read)
        self._read_timer.daemon = True
        self._read_timer.start()
        try:
            super().handle_one_request()
        except OSError:
            self.close_connection = True
        finally:
            self._read_timer.cancel()

    def _interrupt_read(self) -> None:
        # Interrupt blocking header/body reads while keeping the response writable.
        with suppress(OSError):
            self.connection.shutdown(socket.SHUT_RD)

    def _finish_read(self) -> None:
        self._read_timer.cancel()
        self._check_read_deadline()

    def _check_read_deadline(self) -> None:
        if time.perf_counter() >= self._read_deadline:
            raise TimeoutError

    def log_message(self, format: str, *args: object) -> None:
        pass

    def _json(
        self, status: int, payload: dict[str, object], *, challenge: bool = False
    ) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if challenge:
            self.send_header("WWW-Authenticate", 'Basic realm="Glossleaf"')
        self.end_headers()
        self.wfile.write(body)

    def _authorised(self) -> bool:
        values = self.headers.get_all("Authorization", [])
        if len(values) != 1 or not values[0].lower().startswith("basic "):
            return False
        try:
            decoded = base64.b64decode(values[0][6:], validate=True)
        except ValueError:
            return False
        return hmac.compare_digest(
            decoded, f"glossleaf:{self.server.settings.password}".encode("ascii")
        )

    def _payload(self) -> dict[str, Any]:
        lengths = self.headers.get_all("Content-Length", [])
        if (
            self.headers.get("Transfer-Encoding")
            or len(lengths) != 1
            or not lengths[0].isdecimal()
            or len(lengths[0]) > 6
        ):
            raise RequestError(400)
        size = int(lengths[0])
        if size > BODY_LIMIT:
            raise RequestError(413)
        if self.headers.get_content_type() != "application/json":
            raise RequestError(415)
        try:
            body = self.rfile.read(size)
            self._finish_read()
            if len(body) != size:
                raise ValueError
            data = json.loads(body)
        except (ValueError, RecursionError) as exc:
            raise RequestError(400) from exc
        if not isinstance(data, dict):
            raise RequestError(400)
        return data

    def do_GET(self) -> None:
        self._finish_read()
        if self.path == "/health":
            self._json(200, {"status": "ok"})
        else:
            self._json(404, {"error": "Not found."})

    def do_POST(self) -> None:
        self._check_read_deadline()
        if self.path != "/chaptarr":
            self._json(404, {"error": "Not found."})
            return
        if not self._authorised():
            self._json(401, {"error": "Unauthorized."}, challenge=True)
            return
        try:
            payload = self._payload()
            result, status = self._event(payload)
        except RequestError as error:
            self._json(error.status, {"error": "Invalid Chaptarr webhook."})
            return
        self._json(status, result)

    def _event(self, payload: dict[str, Any]) -> tuple[dict[str, object], int]:
        event = payload.get("eventType")
        if not isinstance(event, str):
            raise RequestError(400)
        if event.lower() == "test":
            return {"status": "ok"}, 200
        if event.lower() != "download" or payload.get("isUpgrade") is True:
            return {"completed": 0, "skipped": 0, "ignored": 0, "failed": 0}, 200
        if "bookFiles" not in payload:
            raise RequestError(400)
        files = payload["bookFiles"]
        if not isinstance(files, list) or len(files) > FILE_LIMIT:
            raise RequestError(400)
        paths: list[Path] = []
        ignored = 0
        for entry in files:
            if not isinstance(entry, dict):
                raise RequestError(400)
            relative = _safe_relative(entry.get("path"), self.server.settings.prefix)
            if relative is None:
                ignored += 1
            elif relative not in paths:
                paths.append(relative)
        if len(paths) > BOOK_LIMIT:
            raise RequestError(400)
        if not paths:
            return {"completed": 0, "skipped": 0, "ignored": ignored, "failed": 0}, 200
        if not self.server.conversions.acquire(blocking=False):
            return {
                "completed": 0,
                "skipped": 0,
                "ignored": ignored,
                "failed": len(paths),
            }, 503
        try:
            return self._convert(paths, ignored)
        finally:
            self.server.conversions.release()

    @staticmethod
    def _published(destination: Path) -> bool:
        try:
            status = os.lstat(destination)
        except FileNotFoundError:
            return False
        if stat.S_ISREG(status.st_mode) and not _reparse(status):
            return True
        raise OSError("unsafe destination")

    @staticmethod
    def _remaining(deadline: float) -> float:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        return remaining

    def _convert(
        self, paths: list[Path], ignored: int
    ) -> tuple[dict[str, object], int]:
        counts = {"completed": 0, "skipped": 0, "ignored": ignored, "failed": 0}
        deadline = time.monotonic() + EVENT_SECONDS
        for relative in paths:
            if time.monotonic() >= deadline:
                counts["failed"] += 1
                continue
            destination = self.server.settings.output_root / relative
            try:
                _real_components(
                    self.server.settings.output_root, relative.parent, create=True
                )
                if self._published(destination):
                    counts["skipped"] += 1
                    continue
                staged = _stage_source(self.server.settings, relative)
                try:
                    self._remaining(deadline)
                    book = Book.read(staged)
                    self._remaining(deadline)
                    plan = plan_book(book, self.server.settings.profile)
                    self._remaining(deadline)
                    if not plan.candidates:
                        counts["ignored"] += 1
                        continue
                    apply_plan(book, plan)
                    remaining = self._remaining(deadline)
                    try:
                        publish(
                            book,
                            destination,
                            overwrite=False,
                            validation_timeout=remaining,
                        )
                    except FileExistsError:
                        if self._published(destination):
                            counts["skipped"] += 1
                            continue
                        raise
                    counts["completed"] += 1
                finally:
                    staged.unlink(missing_ok=True)
            except (OSError, TimeoutError, ValueError):
                counts["failed"] += 1
        status = (
            200
            if counts["failed"] == 0
            else 503 if time.monotonic() >= deadline else 500
        )
        return cast(dict[str, object], counts), status


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Receive Chaptarr EPUB notifications.")
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", default=8766, type=int)
    parser.add_argument("--container", action="store_true")
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("--port must be from 0 through 65535")
    try:
        bind = IPv4Address(args.bind)
    except ValueError:
        parser.error("--bind must be an IPv4 address")
    if bind.is_unspecified and not args.container:
        parser.error("--bind 0.0.0.0 requires --container")
    if not (bind.is_unspecified or bind.is_loopback or bind.is_private):
        parser.error("--bind must be loopback or a private network address")
    try:
        server = ChaptarrServer(str(bind), args.port, settings_from_environment())
    except (OSError, ValueError) as error:
        parser.error(str(error))
    display_bind = "127.0.0.1" if bind.is_unspecified else str(bind)
    print(
        f"Chaptarr webhook: http://{display_bind}:{server.server_port}/chaptarr",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
