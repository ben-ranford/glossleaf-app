"""Private, bounded temporary storage for local conversion jobs."""

from __future__ import annotations

import os
import shutil
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from secrets import token_urlsafe
from time import monotonic
from typing import BinaryIO

from glossleaf.render import AnnotationPlan

COPY_CHUNK = 64 * 1024


class JobExpired(ValueError):
    """The requested job is absent or has expired."""


class JobBusy(ValueError):
    """The service has no capacity, or a job is already in use."""


class UploadTooLarge(ValueError):
    """The upload exceeds the configured private-storage limit."""


@dataclass
class Job:
    """An EPUB and its in-memory annotation state."""

    directory: Path
    source: Path
    plan: AnnotationPlan | None = None
    revision: str = ""
    advanced_dispatch: Callable[[dict[str, object]], str] | None = None
    advanced_model: str = ""
    advanced_provider: str = ""
    advanced_requested_model: str = ""
    advanced_used: bool = False
    advanced_cache: dict[str, str] = field(default_factory=dict)
    advanced_resolved_revision: str = ""
    advanced_result: dict[str, int] = field(default_factory=dict)
    advanced_omission_reasons: dict[str, int] = field(default_factory=dict)


@dataclass
class _Record:
    job: Job
    last_used: float


class JobStore:
    """Own temporary EPUB files until they expire or the store closes."""

    def __init__(
        self,
        root: Path,
        *,
        max_jobs: int = 8,
        max_bytes: int = 64 * 1024 * 1024,
        max_active: int = 2,
        expiry_seconds: float = 60 * 60,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        if min(max_jobs, max_bytes, max_active, expiry_seconds) <= 0:
            raise ValueError("Job-store limits must be positive.")
        self.root = root
        self.max_jobs = max_jobs
        self.max_bytes = max_bytes
        self.max_active = max_active
        self.expiry_seconds = expiry_seconds
        self._clock = clock
        self._records: dict[str, _Record] = {}
        self._creating_directories: dict[str, Path] = {}
        self._active: set[str] = set()
        self._lock = threading.RLock()
        self._closed = False

    def __enter__(self) -> JobStore:
        if self.root.exists() and (not self.root.is_dir() or self.root.is_symlink()):
            raise ValueError("Job storage must be a real directory.")
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        return self

    def __exit__(
        self, exception_type: object, exception: object, traceback: object
    ) -> None:
        self.close()

    def close(self) -> None:
        """Remove every stored job. Safe to call more than once."""
        with self._lock:
            records = tuple(self._records.values())
            creating = tuple(self._creating_directories.values())
            self._records.clear()
            self._creating_directories.clear()
            self._active.clear()
            self._closed = True
        for directory in (*creating, *(record.job.directory for record in records)):
            self._remove(directory)

    def create(self, stream: BinaryIO, size: int) -> str:
        """Copy one bounded upload and return its opaque identifier."""
        if size < 0 or size > self.max_bytes:
            raise UploadTooLarge("The EPUB exceeds the file limit.")
        with self._lock:
            if self._closed:
                raise JobBusy("The local conversion service is shutting down.")
            self._reap_locked()
            if len(self._records) + len(self._creating_directories) >= self.max_jobs:
                raise JobBusy("The local conversion queue is full.")
            identifier = self._identifier()
            directory = self.root / identifier
            directory.mkdir(mode=0o700)
            source = directory / "source.epub"
            self._creating_directories[identifier] = directory
        try:
            copied = self._copy(stream, source, size)
            if copied != size:
                raise ValueError("The EPUB upload ended unexpectedly.")
        except BaseException:
            with self._lock:
                self._creating_directories.pop(identifier, None)
            self._remove(directory)
            raise
        with self._lock:
            self._creating_directories.pop(identifier, None)
            if self._closed:
                closing = True
            else:
                closing = False
                self._records[identifier] = _Record(
                    Job(directory=directory, source=source), self._clock()
                )
        if closing:
            self._remove(directory)
            raise JobBusy("The local conversion service is shutting down.")
        return identifier

    @contextmanager
    def acquire(self, identifier: str) -> Iterator[Job]:
        """Grant exclusive access to an unexpired job for one operation."""
        with self._lock:
            if self._closed:
                raise JobExpired("This conversion is no longer available.")
            self._reap_locked()
            record = self._records.get(identifier)
            if record is None:
                raise JobExpired("This conversion is no longer available.")
            if identifier in self._active or len(self._active) >= self.max_active:
                raise JobBusy("The conversion is already in progress.")
            self._active.add(identifier)
        try:
            yield record.job
        finally:
            with self._lock:
                self._active.discard(identifier)
                current = self._records.get(identifier)
                if current is not None:
                    current.last_used = self._clock()

    def reap(self) -> int:
        """Remove idle jobs whose configured lifetime has elapsed."""
        with self._lock:
            return self._reap_locked()

    def discard(self, identifier: str) -> bool:
        """Remove one idle job now. Return false when it is already absent."""
        with self._lock:
            record = self._records.get(identifier)
            if record is None:
                return False
            if identifier in self._active:
                raise JobBusy("The conversion is already in progress.")
            self._remove(record.job.directory)
            self._records.pop(identifier)
            return True

    def _identifier(self) -> str:
        identifier = token_urlsafe(24)
        while identifier in self._records or identifier in self._creating_directories:
            identifier = token_urlsafe(24)
        return identifier

    def _copy(self, stream: BinaryIO, source: Path, size: int) -> int:
        copied = 0
        with source.open("xb") as target:
            os.chmod(source, 0o600)
            while copied < size:
                chunk = stream.read(min(COPY_CHUNK, size - copied))
                if not chunk:
                    break
                copied += len(chunk)
                target.write(chunk)
            target.flush()
            os.fsync(target.fileno())
        return copied

    def _reap_locked(self) -> int:
        now = self._clock()
        expired = [
            identifier
            for identifier, record in self._records.items()
            if identifier not in self._active
            and now - record.last_used >= self.expiry_seconds
        ]
        for identifier in expired:
            record = self._records[identifier]
            self._remove(record.job.directory)
            self._records.pop(identifier)
        return len(expired)

    @staticmethod
    def _remove(directory: Path) -> None:
        if directory.exists():
            shutil.rmtree(directory)
