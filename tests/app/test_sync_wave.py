"""Session, journal, job, and durability regressions for the SYNC package."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path

import pytest
from flask import Flask

from mat_viewer.api import register_api
from mat_viewer.app import ViewerBackend, scene_controls
from mat_viewer.app.projection_controls import accept_projection_ticket
from mat_viewer.app.scientific_jobs import ScientificJobs
from mat_viewer.app.session_limits import refuse_multiworker_session
from mat_viewer.presets.core import replace_json_file
from mat_viewer.workbench.artifacts import Artifacts


def _backend(tmp_path: Path) -> ViewerBackend:
    return ViewerBackend(preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path))


def _client(backend: ViewerBackend):
    server = Flask("sync-wave")
    register_api(type("Dash", (), {"server": server})(), backend)
    return server.test_client()


def test_each_scene_keeps_its_own_pending_snapshot(tmp_path):
    backend = _backend(tmp_path)
    try:
        first = backend.active_scene_id()
        second = backend.create_scene(
            structure=backend.get_state(first)["structure"], label="Second"
        )["id"]
        backend.patch_state({"axis_scale": 0.4}, scene_id=first, broadcast=True)
        backend.patch_state({"axis_scale": 0.8}, scene_id=second, broadcast=True)
        assert backend.peek_pending_state(first)["axis_scale"] == pytest.approx(0.4)
        assert backend.peek_pending_state(second)["axis_scale"] == pytest.approx(0.8)
        assert backend.pop_pending_state(first)["scene_id"] == first
        assert backend.peek_pending_state(second)["scene_id"] == second
        assert backend.pending_state["scene_id"] == second
    finally:
        backend.close()


def test_get_state_does_not_mutate_the_shared_snapshot(tmp_path):
    backend = _backend(tmp_path)
    try:
        backend.current_state.pop("geometry_version", None)
        returned = backend.get_state()
        assert "geometry_version" in returned
        assert "geometry_version" not in backend.current_state
        returned["axis_scale"] = 9
        assert backend.current_state.get("axis_scale") != 9
    finally:
        backend.close()


def test_view_updates_cursor_matches_the_snapshot_head(tmp_path):
    backend = _backend(tmp_path)
    try:
        scene_id = backend.active_scene_id()
        value = 1.2345678901234567
        figure = {
            "data": [{
                "type": "scatter3d",
                "x": [value] * 400,
                "y": [0.0] * 400,
                "z": [0.0] * 400,
            }],
            "layout": {"scene": {"aspectmode": "data"}},
        }
        published = backend.broadcast_figure(
            scene_id=scene_id, figure=figure, state=backend.get_state(scene_id)
        )
        assert published["type"] == "figure"
        stored = backend._figure_broadcasts[-1]
        copied = backend.figure_broadcasts_since(0)[-1]
        assert copied["figure"] is stored["figure"]
        assert copied["state"] is not stored.get("state")
        assert copied["figure"]["data"][0]["x"][0] == value
        assert json.loads(json.dumps(copied["figure"]))["data"][0]["x"][0] == value
        client = _client(backend)
        observed = backend.latest_figure_seq()

        def later():
            return observed + 50

        backend.latest_figure_seq = later
        first = client.get("/api/v2/view-updates?since=0").get_json()
        assert first["cursor"] == observed
        assert first["updates"][-1]["figure"]["data"][0]["x"][0] == value
        second = client.get(f"/api/v2/view-updates?since={first['cursor']}").get_json()
        assert second["updates"] == []
        assert len(json.dumps(second)) < len(json.dumps(first))
    finally:
        backend.close()


def test_failed_intent_keeps_its_sequence_for_retry(tmp_path):
    backend = _backend(tmp_path)
    try:
        with pytest.raises(ValueError, match="unknown intent"):
            backend.apply_intent(
                {"type": "not-an-intent", "client_id": "retry", "client_seq": 1, "payload": {}}
            )
        result = backend.apply_intent(
            {
                "type": "set_style",
                "client_id": "retry",
                "client_seq": 1,
                "payload": {"atom_scale": 1.25},
            }
        )
        assert result["state"]["atom_scale"] == pytest.approx(1.25)
    finally:
        backend.close()


def test_projection_tickets_are_per_client_and_generation():
    assert accept_projection_ticket("scene", 5, client_id="tab-a", generation=1)
    assert not accept_projection_ticket("scene", 4, client_id="tab-a", generation=1)
    assert accept_projection_ticket("scene", 1, client_id="tab-a", generation=2)
    assert accept_projection_ticket("scene", 1, client_id="tab-b", generation=1)
    assert accept_projection_ticket("scene", 2)
    assert not accept_projection_ticket("scene", 1)


def test_poll_fence_expires_one_browser_without_clearing_another():
    scenes = dict(scene_controls._browser_scenes)
    epochs = dict(scene_controls._browser_epochs)
    seen = dict(scene_controls._browser_seen)
    try:
        scene_controls._browser_scenes["expired"] = "scene-old"
        scene_controls._browser_epochs["expired"] = 9
        scene_controls._browser_seen["expired"] = time.monotonic() - scene_controls._FENCE_CLIENT_TTL_SECONDS - 5
        scene_controls._browser_scenes["fresh"] = "scene-new"
        scene_controls._browser_epochs["fresh"] = 4
        scene_controls._browser_seen["fresh"] = time.monotonic()
        scene_controls.note_interaction_epoch("keeper", 1)
        assert "expired" not in scene_controls._browser_epochs
        assert scene_controls._browser_epochs["fresh"] == 4
        assert scene_controls._browser_epochs["keeper"] == 1
    finally:
        scene_controls._browser_scenes.clear()
        scene_controls._browser_scenes.update(scenes)
        scene_controls._browser_epochs.clear()
        scene_controls._browser_epochs.update(epochs)
        scene_controls._browser_seen.clear()
        scene_controls._browser_seen.update(seen)


def test_bond_policy_reload_advances_render_revision(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from mat_viewer.app import backend_core
    from mat_viewer.loader import build_loaded_crystal

    backend = _backend(tmp_path)
    try:
        scene_id = backend.active_scene_id()
        before = backend.render_revision(scene_id)
        direct = build_loaded_crystal(
            name="direct-water",
            cif_path="benchmarks/structures/molecular_water.cif",
            source="direct",
        )
        backend.bundles[direct.name] = direct
        monkeypatch.setattr(
            backend_core,
            "current_config",
            lambda: SimpleNamespace(mck_overrides={"bond_scale": 1.0}),
        )
        backend.reload_bond_policy()
        assert backend.render_revision(scene_id) == before + 1
        assert backend.bundles["direct-water"] is direct
    finally:
        backend.close(wait=False)


def test_bond_policy_reload_keeps_active_poll_slot(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from mat_viewer.app import backend_core

    backend = _backend(tmp_path)
    try:
        first = backend.active_scene_id()
        second = backend.create_scene(
            structure=backend.get_state(first)["structure"], label="Second"
        )["id"]
        backend.set_active_scene(first, broadcast=True)
        assert backend.active_scene_id() == first
        monkeypatch.setattr(
            backend_core,
            "current_config",
            lambda: SimpleNamespace(mck_overrides={"bond_scale": 1.0}),
        )
        backend.reload_bond_policy()
        slot = backend.pending_state
        assert isinstance(slot, dict)
        assert slot["scene_id"] == first
        background = backend.peek_pending_state(second)
        assert isinstance(background, dict)
        assert background["scene_id"] == second
    finally:
        backend.close(wait=False)


def test_replace_json_file_keeps_the_previous_document(tmp_path, monkeypatch):
    path = tmp_path / "preset.json"
    path.write_text('{\n  "ok": 1\n}', encoding="utf-8")
    synced = []
    real_fsync = os.fsync

    def record_fsync(fd):
        synced.append(fd)
        return real_fsync(fd)

    monkeypatch.setattr("mat_viewer.presets.core.os.fsync", record_fsync)
    replace_json_file(str(path), {"ok": 2})
    assert json.loads(path.read_text(encoding="utf-8")) == {"ok": 2}
    assert synced

    def fail_dump(*_args, **_kwargs):
        raise RuntimeError("disk")

    monkeypatch.setattr("mat_viewer.presets.core.json.dump", fail_dump)
    with pytest.raises(RuntimeError, match="disk"):
        replace_json_file(str(path), {"ok": 3})
    assert json.loads(path.read_text(encoding="utf-8")) == {"ok": 2}


def test_publish_does_not_hold_the_job_lock(tmp_path):
    archive = tmp_path / "artifact.zip"
    archive.write_bytes(b"content-addressed")
    started, release = threading.Event(), threading.Event()

    def publish(_result):
        started.set()
        assert release.wait(5)
        return {"artifact_id": "abc", "path": str(archive)}

    def discard(_result):
        archive.unlink(missing_ok=True)

    jobs = ScientificJobs()
    try:
        handle = jobs.submit(lambda _cancelled: {"raw": 1}, publish=publish, discard=discard)
        assert started.wait(2)
        cancelled = []

        def do_cancel():
            cancelled.append(jobs.cancel(handle["job_id"]))

        thread = threading.Thread(target=do_cancel)
        thread.start()
        thread.join(1)
        assert not thread.is_alive()
        assert cancelled and cancelled[0]["status"] == "cancelled"
        release.set()
        state = {}
        for _ in range(50):
            state = jobs.status(handle["job_id"])
            if state["phase"] == "cancelled":
                break
            time.sleep(0.02)
        assert state["phase"] == "cancelled"
        assert "result" not in state
        assert archive.is_file()
    finally:
        release.set()
        jobs.close()


def test_sqlite_catalog_uses_wal_and_drops_old_orphan_blobs(tmp_path):
    directory = tmp_path / "artifacts"
    blobs = directory / "blobs"
    blobs.mkdir(parents=True)
    old = blobs / (f"{'ab' * 32}.zip")
    fresh = blobs / (f"{'cd' * 32}.zip")
    old.write_bytes(b"old")
    fresh.write_bytes(b"fresh")
    os.utime(old, (time.time() - 120, time.time() - 120))
    store = Artifacts(directory)
    index = directory / "catalog.sqlite3"
    raw = sqlite3.connect(index)
    raw.execute("CREATE TABLE published (id TEXT PRIMARY KEY, published_ns INTEGER NOT NULL, summary BLOB NOT NULL, blob TEXT)")
    raw.execute("CREATE TABLE reports (recipe TEXT PRIMARY KEY, id TEXT NOT NULL)")
    raw.execute("INSERT INTO published VALUES ('legacy', 1, ?, NULL)", (b"{}",))
    raw.commit()
    raw.close()
    with store._catalog(write=True) as db:
        assert db.execute("PRAGMA busy_timeout").fetchone()[0] >= 5000
        assert str(db.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal"
        version = db.execute("SELECT value FROM schema_meta WHERE key = 'version'").fetchone()
        assert version == ("1",)
        assert db.execute("SELECT id FROM published WHERE id = 'legacy'").fetchone() == ("legacy",)
    removed = store.cleanup_orphans(min_age_s=60)
    assert old.name in removed
    assert fresh.is_file()
    held, release = threading.Event(), threading.Event()

    def hold():
        connection = sqlite3.connect(index, timeout=5)
        connection.execute("BEGIN IMMEDIATE")
        held.set()
        assert release.wait(5)
        connection.commit()
        connection.close()

    thread = threading.Thread(target=hold)
    thread.start()
    assert held.wait(2)
    try:
        raced = sqlite3.connect(index, timeout=0.2)
        with pytest.raises(sqlite3.OperationalError):
            raced.execute("BEGIN IMMEDIATE")
        raced.close()
    finally:
        release.set()
        thread.join(2)


def test_multiworker_session_is_refused(monkeypatch):
    monkeypatch.setenv("WEB_CONCURRENCY", "2")
    with pytest.raises(RuntimeError, match="single worker"):
        refuse_multiworker_session()
    monkeypatch.setenv("WEB_CONCURRENCY", "1")
    refuse_multiworker_session()


def test_dash_upload_sync_carries_metadata_only():
    layout = Path("mat_viewer/app/layout_left_panel.py").read_text(encoding="utf-8")
    script = Path("frontend/assets/native_upload.js").read_text(encoding="utf-8")
    assert "dcc.Upload" not in layout
    assert 'type="file"' in layout
    payload = script[script.index("function triggerDashSync"):script.index("async function forceActiveSceneFromServer")]
    assert "contents" not in payload
    assert "base64" not in payload
    assert "scene_id" in payload
    assert "names" in payload


def test_candidate_callback_generation_drops_the_stale_job():
    from mat_viewer.app.callbacks_candidates import (
        begin_candidate_comparison,
        candidate_comparison_current,
        note_candidate_comparison,
    )

    class _Backend:
        def __init__(self):
            self._lock = threading.Lock()

    backend = _Backend()
    first, _existing, old, stale = begin_candidate_comparison(backend, "scene", ["job", "source", "a"])
    assert old is None and first == 1 and stale is False
    assert note_candidate_comparison(backend, "scene", first, "draw-a")
    second, existing, superseded, stale = begin_candidate_comparison(
        backend, "scene", ["job", "source", "b"], seen_generation=first
    )
    assert existing is None and stale is False
    assert superseded == "draw-a"
    assert second == 2
    late, late_job, late_old, late_stale = begin_candidate_comparison(
        backend, "scene", ["job", "source", "a"], seen_generation=first
    )
    assert late_stale is True and late == second and late_job is None and late_old is None
    assert candidate_comparison_current(backend, "scene", second)
    assert not note_candidate_comparison(backend, "scene", first, "draw-stale")
    assert note_candidate_comparison(backend, "scene", second, "draw-b")
    assert not candidate_comparison_current(backend, "scene", first)
    assert candidate_comparison_current(backend, "scene", second)


def test_repeated_begin_before_note_keeps_generation():
    from mat_viewer.app.callbacks_candidates import (
        begin_candidate_comparison,
        note_candidate_comparison,
    )

    class _Backend:
        def __init__(self):
            self._lock = threading.Lock()

    backend = _Backend()
    key = ["job", "source", "a"]
    first, existing, _old, stale = begin_candidate_comparison(backend, "scene", key)
    assert first == 1 and existing is None and stale is False
    second, existing_again, _old, stale = begin_candidate_comparison(backend, "scene", key)
    assert second == first
    assert existing_again is None and stale is False
    assert note_candidate_comparison(backend, "scene", first, "draw-a")
    assert not note_candidate_comparison(backend, "scene", first, "draw-b")
    again, bound, _old, stale = begin_candidate_comparison(backend, "scene", key)
    assert again == first and bound == "draw-a" and stale is False


def test_extension_rollback_withdraws_journal_rows(tmp_path, monkeypatch):
    monkeypatch.setenv("MATTERVIS_PREWARM", "0")
    from mat_viewer.app.factory import create_app

    source = Path(__file__).resolve().parents[1] / "fixtures" / "cod_1000043.cif"
    app = create_app(root_dir=str(tmp_path), preset_path=str(tmp_path / "preset.json"))
    try:
        api = app.extension_context.structures
        backend = app.crystal_backend
        scene_id = api.register(source).result(30)
        before = backend.latest_figure_seq()

        def fail_after_journal(*_args, **_kwargs):
            backend.broadcast_render_error(scene_id=scene_id, error="candidate")
            raise ValueError("invalid candidate defaults")

        monkeypatch.setattr(backend, "replace_scene_state_with_defaults", fail_after_journal)
        with pytest.raises(ValueError, match="candidate"):
            api.reload(scene_id, source).result(30)
        assert not any(item.get("error") == "candidate" for item in backend._figure_broadcasts)
        assert backend.latest_figure_seq() > before
    finally:
        app.close_extensions()
        app.crystal_backend.close(wait=False)
