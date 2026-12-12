"""Bounded, backend-local jobs for scientific previews.

Workers receive a cancellation probe. An upstream call already in progress
may finish, but a cancelled or evicted job cannot publish its result.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from copy import deepcopy
from dataclasses import dataclass, field
from threading import Event, RLock
from uuid import uuid4

from ..effects.errors import OperationRejected
from .render_worker import shutdown_executor


MAX_SCIENTIFIC_JOBS = 32


def _content_addressed(result) -> bool:
    """A published archive is addressed by its content id and must not be unlinked."""
    return isinstance(result, dict) and bool(result.get("artifact_id"))


@dataclass
class _Job:
    job_id: str = field(default_factory=lambda: uuid4().hex)
    # ``status`` stays ``running`` until publish so existing pollers keep
    # waiting. ``phase`` is the lifecycle: queued, running, staged, published.
    status: str = "running"
    phase: str = "queued"
    capability: str | None = None
    pool: str = "science"
    cancelled: Event = field(default_factory=Event)
    result: dict | None = None
    error: str | None = None
    error_type: str | None = None
    future: Future | None = None
    discard: Callable[[dict], None] | None = None
    publish: Callable | None = None

    def public(self) -> dict:
        payload = {"job_id": self.job_id, "status": self.status, "phase": self.phase}
        if self.result is not None:
            payload["result"] = deepcopy(self.result)
        if self.error is not None:
            payload.update(error=self.error, error_type=self.error_type)
        return payload


class ScientificJobs:
    """Two single-worker pools: science compute, and GUI views or movies.

    A job moves ``queued → running → staged → published``. ``status`` stays
    ``ready`` once published so existing clients keep polling that word.
    Cancel after the content-addressed archive exists does not publish the
    job and does not delete the archive.
    """

    def __init__(self, *, max_jobs: int = MAX_SCIENTIFIC_JOBS, publish_gate=None) -> None:
        self._jobs: dict[str, _Job] = {}
        self._max_jobs = max_jobs
        self._lock = RLock()
        self._science_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="atomaestro-science")
        self._display_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="atomaestro-science-display")
        self._closed = False
        self._publish_gate = publish_gate

    def submit(self, work, *, publish=None, discard=None, capability=None, pool: str = "science") -> dict:
        """Queue work(cancelled) and return a handle without waiting for it."""
        if pool not in {"science", "display"}:
            raise OperationRejected(f"unknown scientific job pool {pool!r}")
        with self._lock:
            if self._closed:
                raise OperationRejected("scientific worker is closed")
            if len(self._jobs) >= self._max_jobs:
                oldest = next((j for j in self._jobs.values() if j.status in {"cancelled", "failed"}), None)
                if oldest is None:
                    oldest = next((j for j in self._jobs.values() if j.status == "ready"), None)
                if oldest is None:
                    raise OperationRejected("scientific job queue is full", status_code=429)
                self._discard(oldest)
                del self._jobs[oldest.job_id]
            job = _Job(discard=discard, publish=publish, capability=capability, pool=pool)
            self._jobs[job.job_id] = job
            executor = self._science_pool if pool == "science" else self._display_pool
            try:
                job.future = executor.submit(self._run, job, work)
            except Exception:
                del self._jobs[job.job_id]
                raise
            return job.public()

    def _run(self, job, work) -> None:
        with self._lock:
            if job.cancelled.is_set():
                return
            job.status = "running"
            job.phase = "running"
        try:
            result = work(job.cancelled.is_set)
            self._finish(job, result)
        except Exception as exc:
            with self._lock:
                if job.cancelled.is_set():
                    return
                job.status = "failed"
                job.phase = "failed"
                job.error = str(exc)
                job.error_type = type(exc).__name__

    def _finish(self, job, result) -> None:
        """Stage, then publish outside the job lock if cancel has not won.

        ``cancel`` only needs the lock long enough to mark the job. It does
        not wait for ``publish``. A cancel that lands after publish returns
        and before the result is stored still withholds the result. A
        content-addressed archive is not unlinked.
        """
        with self._lock:
            if job.status == "cancelled":
                self._release_unpublished(job, result)
                return
            job.phase = "staged"
            job.status = "running"
        if self._publish_gate is not None:
            self._publish_gate(job)
        with self._lock:
            if job.cancelled.is_set() or job.status == "cancelled":
                self._release_unpublished(job, result)
                return
            job.phase = "publishing"
        try:
            published = job.publish(result) if job.publish is not None else result
        except Exception as exc:
            with self._lock:
                if job.cancelled.is_set() or job.status == "cancelled":
                    self._release_unpublished(job, result)
                    return
                job.status = "failed"
                job.phase = "failed"
                job.error = str(exc)
                job.error_type = type(exc).__name__
            return
        with self._lock:
            if job.cancelled.is_set() or job.status == "cancelled":
                withheld = published if isinstance(published, dict) else result
                self._release_unpublished(job, withheld)
                return
            job.result = published
            job.phase = "published"
            job.status = "ready"

    def _release_unpublished(self, job, result) -> None:
        """Drop an unpublished result. Content-addressed archives stay on disk."""
        if job.discard is not None and not _content_addressed(result):
            job.discard(result)
        job.result = None
        job.status = "cancelled"
        job.phase = "cancelled"

    def status(self, job_id: str) -> dict:
        with self._lock:
            return self._jobs[job_id].public()

    def list(self) -> list[dict]:
        """Summarize named jobs without copying reports, images or scientific structures."""
        with self._lock:
            return [{"job_id": j.job_id, "capability": j.capability, "status": j.status, "phase": j.phase,
                     "artifact_id": (j.result or {}).get("artifact_id"), "error": j.error}
                    for j in reversed(self._jobs.values()) if j.capability is not None]

    def cancel(self, job_id: str) -> dict:
        with self._lock:
            job = self._jobs[job_id]
            if job.status != "ready" or job.publish is None:
                self._discard(job)
            return job.public()

    def release(self, job_id: str) -> None:
        """Drop a consumed display job, including a result still being built."""
        with self._lock:
            job = self._jobs.pop(job_id, None)
            if job is not None:
                self._discard(job)

    @staticmethod
    def _discard(job: _Job) -> None:
        job.cancelled.set()
        if job.future:
            job.future.cancel()
        if job.discard and job.result is not None and not _content_addressed(job.result):
            job.discard(job.result)
        job.result = None
        job.status = "cancelled"
        job.phase = "cancelled"

    def close(self, *, wait: bool = True) -> bool:
        with self._lock:
            self._closed = True
            for job in self._jobs.values():
                self._discard(job)
        science = shutdown_executor(self._science_pool, wait=wait)
        display = shutdown_executor(self._display_pool, wait=wait)
        return science and display
