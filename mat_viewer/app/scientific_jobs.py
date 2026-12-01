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


@dataclass
class _Job:
    job_id: str = field(default_factory=lambda: uuid4().hex)
    status: str = "running"
    phase: str = "queued"
    capability: str | None = None
    cancelled: Event = field(default_factory=Event)
    result: dict | None = None
    error: str | None = None
    error_type: str | None = None
    future: Future | None = None
    discard: Callable[[dict], None] | None = None

    def public(self) -> dict:
        payload = {"job_id": self.job_id, "status": self.status, "phase": self.phase}
        if self.result is not None:
            payload["result"] = deepcopy(self.result)
        if self.error is not None:
            payload.update(error=self.error, error_type=self.error_type)
        return payload


class ScientificJobs:
    def __init__(self, *, max_jobs: int = MAX_SCIENTIFIC_JOBS) -> None:
        self._jobs: dict[str, _Job] = {}
        self._max_jobs = max_jobs
        self._lock = RLock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="atomaestro-science")
        self._closed = False

    def submit(self, work, *, discard=None, capability=None) -> dict:
        """Queue work(cancelled) and return a handle without waiting for it."""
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
            job = _Job(discard=discard, capability=capability)
            self._jobs[job.job_id] = job
            try:
                job.future = self._pool.submit(self._run, job, work)
            except Exception:
                del self._jobs[job.job_id]
                raise
            return job.public()

    def _run(self, job, work) -> None:
        with self._lock:
            if job.cancelled.is_set():
                return
            job.phase = "computing"
        try:
            result = work(job.cancelled.is_set)
        except Exception as exc:
            with self._lock:
                if not job.cancelled.is_set():
                    job.status = "failed"
                    job.phase = "failed"
                    job.error = str(exc)
                    job.error_type = type(exc).__name__
            return
        with self._lock:
            if job.cancelled.is_set():
                if job.discard:
                    job.discard(result)
            else:
                job.status = "ready"
                job.phase = "ready"
                job.result = result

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
        if job.discard and job.result is not None:
            job.discard(job.result)
        job.result = None
        job.status = "cancelled"
        job.phase = "cancelled"

    def close(self, *, wait: bool = True) -> bool:
        with self._lock:
            self._closed = True
            for job in self._jobs.values():
                self._discard(job)
        return shutdown_executor(self._pool, wait=wait)
