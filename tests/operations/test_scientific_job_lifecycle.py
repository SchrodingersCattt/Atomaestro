"""Science jobs stage before publish, and views do not share that worker."""

from __future__ import annotations

from threading import Event
from time import sleep

import pytest

from mat_viewer.app.scientific_jobs import ScientificJobs
from mat_viewer.effects.errors import OperationRejected


def test_display_pool_runs_while_the_science_pool_is_busy():
    jobs = ScientificJobs()
    science_entered = Event()
    release_science = Event()
    display_entered = Event()
    names = []

    def science(_cancelled):
        science_entered.set()
        assert release_science.wait(5)
        return {"artifact_id": "science"}

    def display(_cancelled):
        names.append(__import__("threading").current_thread().name)
        display_entered.set()
        return {"view": True}

    try:
        queued = jobs.submit(science, pool="science", capability="composition")
        assert queued["phase"] == "queued"
        assert queued["status"] == "running"
        assert science_entered.wait(5)
        jobs.submit(display, pool="display", capability="view")
        assert display_entered.wait(2), "display work waited behind the science worker"
        assert any(name.startswith("atomaestro-science-display") for name in names)
    finally:
        release_science.set()
        jobs.close()


def test_cancel_after_stage_does_not_publish_or_unlink(tmp_path):
    archive = tmp_path / "artifact.zip"
    archive.write_bytes(b"content-addressed")
    unlinked = Event()

    def gate(job):
        assert job.phase == "staged"
        jobs.cancel(job.job_id)

    jobs = ScientificJobs(publish_gate=gate)

    def work(_cancelled):
        return {"artifact_id": "abc", "path": str(archive)}

    def discard(_result):
        archive.unlink(missing_ok=True)
        unlinked.set()

    try:
        handle = jobs.submit(work, discard=discard, capability="composition")
        state = {}
        for _ in range(100):
            state = jobs.status(handle["job_id"])
            if state["status"] == "cancelled":
                break
            sleep(0.02)
        else:
            raise AssertionError(state)
        assert state["phase"] == "cancelled"
        assert "result" not in state
        assert archive.is_file()
        assert not unlinked.is_set()
    finally:
        jobs.close()


def test_published_job_reports_ready_status():
    jobs = ScientificJobs()
    try:
        handle = jobs.submit(lambda _cancelled: {"artifact_id": "done"}, capability="composition")
        state = {}
        for _ in range(100):
            state = jobs.status(handle["job_id"])
            if state["status"] in {"ready", "failed", "cancelled"}:
                break
            sleep(0.02)
        assert state["status"] == "ready"
        assert state["phase"] == "published"
        assert state["result"]["artifact_id"] == "done"
    finally:
        jobs.close()


def test_unknown_pool_is_rejected():
    jobs = ScientificJobs()
    try:
        with pytest.raises(OperationRejected, match="pool"):
            jobs.submit(lambda _cancelled: {}, pool="other")
    finally:
        jobs.close()
