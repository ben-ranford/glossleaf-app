from __future__ import annotations

from io import BytesIO
from pathlib import Path
from threading import Event, Thread
from typing import Any, BinaryIO, cast

import pytest

import glossleaf.jobs as jobs_module
from glossleaf.jobs import JobBusy, JobExpired, JobStore, UploadTooLarge


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def store(tmp_path: Path, clock: Clock, **limits: Any) -> JobStore:
    return JobStore(tmp_path / "jobs", clock=clock, **limits)


def test_copies_private_source_and_cleans_up(tmp_path: Path) -> None:
    clock = Clock()
    with store(tmp_path, clock) as jobs:
        identifier = jobs.create(BytesIO(b"book"), 4)
        with jobs.acquire(identifier) as job:
            assert job.source.read_bytes() == b"book"
            assert job.directory.parent == jobs.root
            assert job.plan is None
            assert job.revision == ""
            assert job.source.stat().st_mode & 0o777 == 0o600
        directory = job.directory
    assert not directory.exists()


def test_reaps_idle_jobs_and_rejects_expired_access(tmp_path: Path) -> None:
    clock = Clock()
    with store(tmp_path, clock, expiry_seconds=10) as jobs:
        identifier = jobs.create(BytesIO(b"book"), 4)
        clock.now = 10
        assert jobs.reap() == 1
        with pytest.raises(JobExpired, match="no longer"):
            with jobs.acquire(identifier):
                pass
        assert jobs.reap() == 0


def test_active_job_is_not_reaped_and_lifetime_restarts_on_release(
    tmp_path: Path,
) -> None:
    clock = Clock()
    with store(tmp_path, clock, expiry_seconds=10) as jobs:
        identifier = jobs.create(BytesIO(b"book"), 4)
        with jobs.acquire(identifier):
            clock.now = 20
            assert jobs.reap() == 0
        clock.now = 29
        assert jobs.reap() == 0
        clock.now = 30
        assert jobs.reap() == 1


def test_exclusive_access_and_active_limit(tmp_path: Path) -> None:
    clock = Clock()
    with store(tmp_path, clock, max_active=1) as jobs:
        first = jobs.create(BytesIO(b"one"), 3)
        second = jobs.create(BytesIO(b"two"), 3)
        with jobs.acquire(first):
            with pytest.raises(JobBusy, match="already"):
                with jobs.acquire(first):
                    pass
            with pytest.raises(JobBusy, match="already"):
                with jobs.acquire(second):
                    pass
        with jobs.acquire(second) as job:
            assert job.source.read_bytes() == b"two"


def test_enforces_job_and_byte_limits_and_removes_partial_upload(
    tmp_path: Path,
) -> None:
    clock = Clock()
    with store(tmp_path, clock, max_jobs=1, max_bytes=10) as jobs:
        with pytest.raises(UploadTooLarge):
            jobs.create(BytesIO(b"large"), 11)
        with pytest.raises(ValueError, match="ended unexpectedly"):
            jobs.create(BytesIO(b"small"), 9)
        assert list(jobs.root.iterdir()) == []
        identifier = jobs.create(BytesIO(b"four"), 4)
        with pytest.raises(JobBusy, match="queue"):
            jobs.create(BytesIO(b"next"), 4)
        assert identifier


def test_copies_exact_declared_size_without_probing_stream(tmp_path: Path) -> None:
    clock = Clock()
    with store(tmp_path, clock, max_bytes=4) as jobs:
        identifier = jobs.create(BytesIO(b"large"), 1)
        with jobs.acquire(identifier) as job:
            assert job.source.read_bytes() == b"l"


def test_copy_does_not_hold_store_lock(tmp_path: Path) -> None:
    class DelayedStream:
        def __init__(self) -> None:
            self.started = Event()
            self.release = Event()

        def read(self, _: int) -> bytes:
            self.started.set()
            self.release.wait()
            return b"slow"

    clock = Clock()
    delayed = DelayedStream()
    with store(tmp_path, clock, max_jobs=2) as jobs:
        worker = Thread(target=lambda: jobs.create(cast(BinaryIO, delayed), 4))
        worker.start()
        assert delayed.started.wait(1)
        assert jobs.create(BytesIO(b"fast"), 4)
        delayed.release.set()
        worker.join(1)
        assert not worker.is_alive()


def test_copy_reserves_a_job_slot_until_it_finishes(tmp_path: Path) -> None:
    class DelayedStream:
        def __init__(self) -> None:
            self.started = Event()
            self.release = Event()

        def read(self, _: int) -> bytes:
            self.started.set()
            self.release.wait()
            return b"slow"

    clock = Clock()
    delayed = DelayedStream()
    with store(tmp_path, clock, max_jobs=1) as jobs:
        worker = Thread(target=lambda: jobs.create(cast(BinaryIO, delayed), 4))
        worker.start()
        assert delayed.started.wait(1)
        with pytest.raises(JobBusy, match="queue"):
            jobs.create(BytesIO(b"full"), 4)
        delayed.release.set()
        worker.join(1)
        assert not worker.is_alive()


def test_rejects_invalid_limits_and_invalid_storage_path(tmp_path: Path) -> None:
    clock = Clock()
    with pytest.raises(ValueError, match="positive"):
        store(tmp_path, clock, max_jobs=0)
    path = tmp_path / "file"
    path.write_text("not a directory")
    with pytest.raises(ValueError, match="real directory"):
        with JobStore(path, clock=clock):
            pass


def test_close_is_idempotent_and_rejects_further_work(tmp_path: Path) -> None:
    clock = Clock()
    jobs = store(tmp_path, clock)
    jobs.__enter__()
    jobs.close()
    jobs.close()
    with pytest.raises(JobBusy, match="shutting down"):
        jobs.create(BytesIO(b"book"), 4)
    with pytest.raises(JobExpired, match="no longer"):
        with jobs.acquire("unknown"):
            pass


def test_close_during_copy_discards_the_upload(tmp_path: Path) -> None:
    class DelayedStream:
        def __init__(self) -> None:
            self.started = Event()
            self.release = Event()

        def read(self, _: int) -> bytes:
            self.started.set()
            self.release.wait()
            return b"book"

    clock = Clock()
    delayed = DelayedStream()
    result: list[BaseException] = []
    with store(tmp_path, clock) as jobs:
        worker = Thread(
            target=lambda: _capture_create(jobs, cast(BinaryIO, delayed), result)
        )
        worker.start()
        assert delayed.started.wait(1)
        jobs.close()
        delayed.release.set()
        worker.join(1)
    assert isinstance(result[0], JobBusy)
    assert list(jobs.root.iterdir()) == []


def test_close_while_a_job_is_active_does_not_restore_it(tmp_path: Path) -> None:
    clock = Clock()
    with store(tmp_path, clock) as jobs:
        identifier = jobs.create(BytesIO(b"book"), 4)
        with jobs.acquire(identifier):
            jobs.close()
        assert list(jobs.root.iterdir()) == []


def test_discard_removes_only_an_idle_job(tmp_path: Path) -> None:
    clock = Clock()
    with store(tmp_path, clock) as jobs:
        identifier = jobs.create(BytesIO(b"book"), 4)
        assert jobs.discard(identifier)
        assert not jobs.discard(identifier)
        with pytest.raises(JobExpired):
            with jobs.acquire(identifier):
                pass
        active = jobs.create(BytesIO(b"book"), 4)
        with jobs.acquire(active):
            with pytest.raises(JobBusy, match="already"):
                jobs.discard(active)
        assert jobs.discard(active)


def _capture_create(
    jobs: JobStore, stream: BinaryIO, result: list[BaseException]
) -> None:
    try:
        jobs.create(stream, 4)
    except BaseException as error:
        result.append(error)


def test_uses_new_identifier_when_generator_collides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = Clock()
    identifiers = iter(("repeat", "repeat", "fresh"))
    monkeypatch.setattr(jobs_module, "token_urlsafe", lambda _: next(identifiers))
    with store(tmp_path, clock) as jobs:
        assert jobs.create(BytesIO(b"one"), 3) == "repeat"
        assert jobs.create(BytesIO(b"two"), 3) == "fresh"


def test_job_state_is_mutable_across_operations(tmp_path: Path) -> None:
    clock = Clock()
    with store(tmp_path, clock) as jobs:
        identifier = jobs.create(BytesIO(b"book"), 4)
        with jobs.acquire(identifier) as job:
            job.revision = "revision"
        with jobs.acquire(identifier) as job:
            assert job.revision == "revision"
