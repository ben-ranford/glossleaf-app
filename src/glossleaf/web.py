"""Local HTTP interface to the EPUB annotation engine."""

from __future__ import annotations

import argparse
import io
import json
import mimetypes
import os
import re
import secrets
import shutil
import webbrowser
from collections.abc import Callable, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
from socketserver import TCPServer
from tempfile import TemporaryDirectory
from typing import BinaryIO, cast

from glossleaf.advanced import build_provider_dispatch, resolve_advanced
from glossleaf.archive import Book
from glossleaf.cli import publish
from glossleaf.jobs import Job, JobBusy, JobExpired, JobStore, UploadTooLarge
from glossleaf.lmstudio import list_models
from glossleaf.locales import locales
from glossleaf.preview import compare, sample_bytes
from glossleaf.pronunciation import PRONUNCIATION_LANGUAGES
from glossleaf.render import AnnotationPlan, apply_plan, plan_book
from glossleaf.responses import ProviderError
from glossleaf.selection import (
    PROVIDER_LABELS,
    AdvancedSettings,
    Profile,
    profile_from_settings,
)

STATIC = Path(__file__).with_name("static")
JSON_LIMIT = 32 * 1024
_WEB_ADVANCED_KEYS = {"enabled", "provider", "model", "colloquialisms"}


def open_browser(url: str) -> bool:
    """Open a local URL through the operating system browser integration."""
    return webbrowser.open(url)


class RequestError(ValueError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class ReaderServer(ThreadingHTTPServer):
    # Finish active conversions before removing their private directories.
    daemon_threads = False

    def __init__(
        self, bind: str, port: int, jobs: JobStore, *, container: bool = False
    ) -> None:
        self.jobs = jobs
        self.container = container
        super().__init__((bind, port), ReaderRequest)
        actual_port = self.server_port
        names = {bind}
        if IPv4Address(bind).is_loopback:
            names.add("localhost")
        self.authorities = {
            (name if actual_port == 80 else f"{name}:{actual_port}") for name in names
        }

    def accepts_authority(self, authority: str) -> bool:
        """Accept a normal authority or a loopback Docker port remap."""
        if authority in self.authorities:
            return True
        if not self.container:
            return False
        host, separator, port = authority.rpartition(":")
        return (
            separator == ":"
            and port.isdecimal()
            and 1 <= int(port) <= 65535
            and host in {"127.0.0.1", "localhost"}
        )

    def server_bind(self) -> None:
        # Readers connect to the bound address. Startup can proceed offline.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.socket.getsockname()

    def service_actions(self) -> None:
        self.jobs.reap()

    def configured_providers(self) -> list[dict[str, str]]:
        """Return configured remote routes and the selectable local route."""
        providers = []
        for identifier, label in PROVIDER_LABELS.items():
            if identifier == "lmstudio":
                continue
            profile = Profile(
                schema_version=3,
                reading_level="A1",
                advanced=AdvancedSettings(enabled=True, provider=identifier),
            )
            try:
                build_provider_dispatch(AnnotationPlan("", profile, ()))
            except ValueError:
                continue
            providers.append({"id": identifier, "label": label})
        providers.append({"id": "lmstudio", "label": "LM Studio"})
        return providers


class ReaderRequest(BaseHTTPRequestHandler):
    server: ReaderServer
    timeout = 20
    _response_started = False

    def log_message(self, format: str, *args: object) -> None:
        # Paths contain private job IDs.
        pass

    def _headers(
        self, status: int, mime: str, length: int, *, download: bool = False
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; object-src 'none'; base-uri 'none'; "
            "frame-ancestors 'none'; form-action 'none'",
        )
        if download:
            self.send_header(
                "Content-Disposition", 'attachment; filename="annotated.epub"'
            )
        self._response_started = True
        self.end_headers()

    def _json(self, status: int, payload: dict[str, object]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode()
        self._headers(status, "application/json", len(body))
        self.wfile.write(body)

    def _local_request(self) -> None:
        host = self.headers.get("Host", "")
        if not self.server.accepts_authority(host):
            raise RequestError(403, "Open the address printed by Glossleaf.")
        origin = self.headers.get("Origin")
        if origin is not None and origin != f"http://{host}":
            raise RequestError(403, "Open this book from the local reader interface.")
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            raise RequestError(403, "Open this book from the local reader interface.")

    def _file(self, path: Path, mime: str, *, download: bool = False) -> None:
        with path.open("rb") as stream:
            self._headers(
                200, mime, os.fstat(stream.fileno()).st_size, download=download
            )
            shutil.copyfileobj(stream, self.wfile)

    def do_GET(self) -> None:
        self._run(self._static)

    def _static(self) -> None:
        self._local_request()
        if self.path == "/api/locales":
            self._json(
                200,
                {
                    "locales": [
                        {
                            "tag": locale.tag,
                            "autonym": locale.autonym,
                            "direction": locale.direction,
                            "offline": locale.offline,
                        }
                        for locale in locales()
                    ],
                    "pronunciation_languages": [
                        {"tag": tag, "label": language.label}
                        for tag, language in PRONUNCIATION_LANGUAGES.items()
                    ],
                },
            )
            return
        if self.path == "/api/providers":
            configured = {route["id"] for route in self.server.configured_providers()}
            self._json(
                200,
                {
                    "providers": [
                        {
                            "id": identifier,
                            "label": label,
                            "configured": identifier in configured,
                        }
                        for identifier, label in PROVIDER_LABELS.items()
                    ]
                },
            )
            return
        if self.path == "/api/lmstudio/models":
            try:
                models = list_models()
            except (ProviderError, ValueError) as exc:
                raise RequestError(503, "LM Studio is unavailable.") from exc
            self._json(200, {"models": list(models)})
            return
        if self.path != "/" and not self.path.startswith("/static/"):
            raise RequestError(404, "File not found.")
        name = "index.html" if self.path == "/" else self.path.removeprefix("/static/")
        if not re.fullmatch(r"[a-zA-Z0-9_./-]+", name):
            raise RequestError(404, "File not found.")
        path = (STATIC / name).resolve()
        if not path.is_relative_to(STATIC) or not path.is_file():
            raise RequestError(404, "File not found.")
        self._file(path, mimetypes.guess_type(path)[0] or "application/octet-stream")

    def _length(self) -> int:
        sizes = self.headers.get_all("Content-Length", [])
        if self.headers.get("Transfer-Encoding") or len(sizes) != 1:
            raise RequestError(411, "Send one Content-Length header.")
        if not re.fullmatch(r"[0-9]{1,18}", sizes[0]):
            raise RequestError(400, "Invalid content length.")
        return int(sizes[0])

    def _settings(self) -> dict[str, object]:
        if self.headers.get_content_type() != "application/json":
            raise RequestError(415, "Send reader settings as JSON.")
        size = self._length()
        if size > JSON_LIMIT:
            raise RequestError(413, "The reader settings exceed the size limit.")
        try:
            data = json.loads(self.rfile.read(size))
        except (ValueError, RecursionError) as exc:
            raise RequestError(400, "Malformed JSON settings.") from exc
        if not isinstance(data, dict):
            raise RequestError(400, "Send a JSON object.")
        return data

    def _profile(self, data: dict[str, object]) -> Profile:
        advanced = data.get("advanced")
        if advanced is not None:
            if not isinstance(advanced, dict) or set(advanced) - _WEB_ADVANCED_KEYS:
                raise RequestError(
                    422, "Advanced request limits are configured by the operator."
                )
        return profile_from_settings(data)

    def _preview(self, job: Job, profile: Profile) -> dict[str, object]:
        pronunciation = profile.hint_type == "pronunciation"
        book = Book.read(job.source, pronunciation=pronunciation)
        plan = plan_book(book, profile)
        before, after = compare(book, plan) if plan.candidates else ("", [])
        job.plan = plan
        job.revision = secrets.token_urlsafe(24)
        job.advanced_resolved_revision = ""
        job.advanced_result.clear()
        job.advanced_omission_reasons.clear()
        result: dict[str, object] = {
            "before": before,
            "after": after,
            "count": len(plan.candidates),
            "revision": job.revision,
        }
        if pronunciation:
            result.update(
                source_language=plan.profile.source_language,
                language=plan.profile.effective_language,
            )
        if not plan.candidates:
            result["message"] = (
                "No eligible text for pronunciation hints. Check the book language "
                "and your known words."
                if pronunciation
                else "No words qualified for hints. Check the reading level "
                "and your known words."
            )
        return result

    def _post(self) -> None:
        self._local_request()
        jobs = self.server.jobs
        if self.path == "/api/sample":
            if self._length():
                raise RequestError(400, "The sample request takes an empty body.")
            sample = sample_bytes()
            self._json(201, {"id": jobs.create(io.BytesIO(sample), len(sample))})
            return
        if self.path == "/api/books":
            if self.headers.get_content_type() not in {
                "application/epub+zip",
                "application/octet-stream",
            }:
                raise RequestError(415, "Choose an EPUB file.")
            self._json(
                201, {"id": jobs.create(cast(BinaryIO, self.rfile), self._length())}
            )
            return
        route = re.fullmatch(
            r"/api/books/([A-Za-z0-9_-]+)/(preview|advanced|export)", self.path
        )
        if not route:
            raise RequestError(404, "Conversion endpoint not found.")
        data = self._settings()
        with jobs.acquire(route[1]) as job:
            if route[2] == "preview":
                job.plan = None
                self._json(200, self._preview(job, self._profile(data)))
                return
            if route[2] == "advanced":
                self._advanced(job, route[1], data)
                return
            if job.plan is None or data.get("revision") != job.revision:
                raise RequestError(
                    409, "Preview the current settings before exporting."
                )
            advanced = job.plan.profile.advanced
            if (
                advanced is not None
                and advanced.enabled
                and job.advanced_resolved_revision != job.revision
            ):
                raise RequestError(
                    409, "Use Advanced hints before exporting this preview."
                )
            if not job.plan.candidates:
                raise RequestError(422, "No words qualified for hints.")
            book = Book.read(
                job.source,
                pronunciation=job.plan.profile.hint_type == "pronunciation",
            )
            apply_plan(book, job.plan)
            output = job.directory / "annotated.epub"
            try:
                publish(book, output, overwrite=True)
                self._file(output, "application/epub+zip", download=True)
            finally:
                output.unlink(missing_ok=True)

    def _advanced(self, job: Job, identifier: str, data: dict[str, object]) -> None:
        if job.plan is None or data.get("revision") != job.revision:
            raise RequestError(
                409, "Preview the current settings before using Advanced hints."
            )
        advanced = job.plan.profile.advanced
        if advanced is None or not advanced.enabled:
            raise RequestError(
                422, "Choose Advanced hints and refresh the preview first."
            )
        if advanced.provider not in {
            provider["id"] for provider in self.server.configured_providers()
        }:
            raise RequestError(422, "The selected Advanced route is not configured.")
        requested_model = (
            advanced.model or "" if advanced.provider == "lmstudio" else ""
        )
        if (
            job.advanced_dispatch is not None
            and (
                job.advanced_provider != advanced.provider
                or job.advanced_requested_model != requested_model
            )
            and job.advanced_used
        ):
            raise RequestError(
                422,
                "The Advanced route is locked for this book after a provider request.",
            )
        if job.advanced_dispatch is None or (
            job.advanced_provider,
            job.advanced_requested_model,
        ) != (advanced.provider, requested_model):
            job.advanced_used = True
            job.advanced_dispatch, job.advanced_model = build_provider_dispatch(
                job.plan
            )
            job.advanced_provider = advanced.provider
            job.advanced_requested_model = requested_model
            job.advanced_cache.clear()
            job.advanced_resolved_revision = ""
            job.advanced_result.clear()
            job.advanced_omission_reasons.clear()
        if job.advanced_resolved_revision == job.revision:
            result_plan = job.plan
        else:
            result = resolve_advanced(
                Book.read(job.source),
                job.plan,
                dispatch=job.advanced_dispatch,
                model=job.advanced_model,
                cache=job.advanced_cache,
            )
            job.plan = result.plan
            job.revision = secrets.token_urlsafe(24)
            job.advanced_resolved_revision = job.revision
            job.advanced_result = {
                "resolved": result.resolved,
                "omitted": result.omitted,
                "provider_requests": result.provider_requests,
                "provider_accepted": result.provider_accepted,
                "fallbacks": result.fallbacks,
                "cache_hits": result.cache_hits,
                "discoveries": result.discoveries,
            }
            job.advanced_omission_reasons = result.omission_reason_counts
            result_plan = result.plan
        assert result_plan is not None
        before, after = (
            compare(Book.read(job.source), result_plan)
            if result_plan.candidates
            else ("", [])
        )
        response: dict[str, object] = {
            "before": before,
            "after": after,
            "count": len(result_plan.candidates),
            "revision": job.revision,
            "advanced": {
                **job.advanced_result,
                "omission_reasons": job.advanced_omission_reasons,
            },
        }
        if not result_plan.candidates:
            response["message"] = "No Advanced hints qualified."
        self._json(200, response)

    def _discard(self) -> None:
        self._local_request()
        match = re.fullmatch(r"/api/books/([A-Za-z0-9_-]+)", self.path)
        if not match:
            raise RequestError(404, "Book not found.")
        self.server.jobs.discard(match[1])
        self._headers(204, "application/json", 0)

    def do_DELETE(self) -> None:
        self._run(self._discard)

    def do_POST(self) -> None:
        self._run(self._post)

    def _run(self, operation: Callable[[], None]) -> None:
        try:
            operation()
        except RequestError as exc:
            self._json(exc.status, {"error": str(exc)})
        except JobExpired:
            self._json(410, {"error": "This book expired. Choose the file again."})
        except JobBusy:
            self._json(429, {"error": "Glossleaf is busy. Try again shortly."})
        except UploadTooLarge:
            self._json(413, {"error": "The EPUB exceeds the upload size limit."})
        except ValueError as exc:
            self._json(422, {"error": str(exc)})
        except (BrokenPipeError, ConnectionResetError):
            return
        except OSError:
            if not self._response_started:
                self._json(503, {"error": "Could not complete the request. Try again."})


def main(argv: Sequence[str] | None = None, *, launch_browser: bool = False) -> int:
    parser = argparse.ArgumentParser(prog="glossleaf-web")
    parser.add_argument(
        "--bind", type=IPv4Address, default="127.0.0.1", help="Local IPv4 address"
    )
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--container",
        action="store_true",
        help="Allow a container listener when used with --bind 0.0.0.0.",
    )
    args = parser.parse_args(argv)
    address: IPv4Address = args.bind
    if not 0 <= args.port <= 65535:
        parser.error("Choose a port between 0 and 65535.")
    networks = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    if address.is_unspecified and not args.container:
        parser.error("Use --container before binding to 0.0.0.0.")
    if (
        not address.is_unspecified
        and not address.is_loopback
        and not any(address in IPv4Network(net) for net in networks)
    ):
        parser.error("Choose the loopback address or a specific private LAN address.")
    with (
        TemporaryDirectory(prefix="glossleaf-") as private,
        JobStore(Path(private)) as jobs,
        ReaderServer(str(address), args.port, jobs, container=args.container) as server,
    ):
        host = "127.0.0.1" if address.is_unspecified else str(address)
        url = f"http://{host}:{server.server_port}/"
        print(f"Open {url}", flush=True)
        if launch_browser:
            open_browser(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0
