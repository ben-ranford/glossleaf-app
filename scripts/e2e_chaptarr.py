"""Shared authenticated Chaptarr webhook checks for installed and Docker E2E."""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

Validator = Callable[[Path], None]


def _digest(path: Path) -> bytes:
    return hashlib.sha256(path.read_bytes()).digest()


def _authorization(password: str) -> str:
    wire = f"glossleaf:{password}".encode("iso-8859-1")
    return "Basic " + base64.b64encode(wire).decode("ascii")


def _post(
    url: str, password: str, payload: dict[str, object]
) -> tuple[int, dict[str, object]]:
    request = Request(
        url + "chaptarr",
        data=json.dumps(payload, separators=(",", ":")).encode(),
        headers={
            "Authorization": _authorization(password),
            "Content-Type": "application/json",
        },
    )
    with urlopen(request, timeout=90) as response:
        body = json.loads(response.read())
        if not isinstance(body, dict):
            raise RuntimeError("Chaptarr response was not a JSON object")
        return response.status, body


def _counts(payload: dict[str, object], **expected: int) -> None:
    for key, value in expected.items():
        if payload.get(key) != value:
            raise RuntimeError(f"Unexpected Chaptarr {key} count")


def exercise(
    url: str,
    *,
    password: str,
    input_root: Path,
    output_root: Path,
    relative_book: Path,
    validate: Validator,
) -> None:
    """Prove Test, Download, replay, and auth handling against one receiver."""
    source = input_root / relative_book
    destination = output_root / relative_book
    source_digest = _digest(source)
    test: dict[str, object] = {"eventType": "Test"}
    status, response = _post(url, password, test)
    if status != 200 or response != {"status": "ok"}:
        raise RuntimeError("Chaptarr Test was not accepted")
    if destination.exists() or _digest(source) != source_digest:
        raise RuntimeError("Chaptarr Test touched a book")

    event = {
        "eventType": "Download",
        "isUpgrade": False,
        "bookFiles": [{"path": f"/ebooks/{relative_book.as_posix()}"}],
    }
    status, response = _post(url, password, event)
    if status != 200:
        raise RuntimeError("Chaptarr Download was not accepted")
    _counts(response, completed=1, skipped=0, ignored=0, failed=0)
    if _digest(source) != source_digest or not destination.is_file():
        raise RuntimeError("Chaptarr Download did not preserve and publish the book")
    validate(destination)
    published_digest = _digest(destination)
    published_mtime = destination.stat().st_mtime_ns

    status, response = _post(url, password, event)
    if status != 200:
        raise RuntimeError("Chaptarr replay was not accepted")
    _counts(response, completed=0, skipped=1, ignored=0, failed=0)
    if (
        _digest(destination) != published_digest
        or destination.stat().st_mtime_ns != published_mtime
    ):
        raise RuntimeError("Chaptarr replay overwrote the published EPUB")

    bad = Request(
        url + "chaptarr",
        data=b"{}",
        headers={
            "Authorization": _authorization("wrong-password"),
            "Content-Type": "application/json",
        },
    )
    try:
        urlopen(bad, timeout=10)
    except HTTPError as error:
        if error.code != 401 or not error.headers.get(
            "WWW-Authenticate", ""
        ).startswith("Basic"):
            raise RuntimeError(
                "Chaptarr bad auth did not receive a Basic challenge"
            ) from error
    else:
        raise RuntimeError("Chaptarr accepted invalid credentials")
