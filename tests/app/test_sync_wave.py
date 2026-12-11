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


@pytest.fixture
def fresh_projection_tickets(monkeypatch):
    """Give the test its own ticket table instead of the process-wide one."""
    from mat_viewer.app import projection_controls

    table: dict = {}
    monkeypatch.setattr(projection_controls, "_PROJECTION_TICKETS", table)
    return table


def test_projection_tickets_are_per_client_and_generation(fresh_projection_tickets):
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


class _Registry:
    def __init__(self):
        self.callbacks = {}

    def callback(self, *_args, **_kwargs):
        def register(fn):
            self.callbacks[fn.__name__] = fn
            return fn

        return register


def test_projection_click_from_the_previous_canvas_commits(
    tmp_path, monkeypatch, fresh_projection_tickets
):
    """Generations are one process-wide counter; compare them per scene."""
    from types import SimpleNamespace

    from dash import no_update

    from mat_viewer.app import callbacks_view

    backend = _backend(tmp_path)
    try:
        scene_a = backend.active_scene_id()
        scene_b = backend.create_scene(
            structure=backend.get_state(scene_a)["structure"], label="Second"
        )["id"]
        backend.set_projection("perspective", scene_id=scene_b, broadcast=False)
        generation_a = backend.scene_generation(scene_a)
        generation_b = backend.scene_generation(scene_b)
        assert generation_a != generation_b
        registry = _Registry()
        callbacks_view.register_view_callbacks(registry, backend)
        sync = registry.callbacks["sync_view_projection_from_state"]
        monkeypatch.setattr(
            callbacks_view,
            "callback_context",
            SimpleNamespace(
                triggered_id="view-projection-ticket",
                triggered=[{"prop_id": "view-projection-ticket.data"}],
            ),
        )
        # Tab B is selected while the canvas still shows scene A.
        click = {
            "projection": "orthographic",
            "ticket": 1,
            "scene_generation": generation_a,
            "scene_id": scene_a,
            "client_id": "page-a",
        }
        committed = sync(None, scene_b, "orthographic", click)
        assert committed[0] is not no_update
        assert backend.get_state(scene_b)["projection"] == "orthographic"
        assert ("page-a", scene_b, str(generation_b)) in fresh_projection_tickets

        # The same scene at another generation was closed and reopened.
        reopened = dict(click, projection="perspective", ticket=2, scene_id=scene_b,
                        scene_generation=generation_b + 100)
        assert sync(None, scene_b, "perspective", reopened) == (no_update,) * 4
        assert backend.get_state(scene_b)["projection"] == "orthographic"
        # An older ticket on the same key still loses to the accepted one.
        older = dict(click, projection="perspective", ticket=0)
        assert sync(None, scene_b, "perspective", older) == (no_update,) * 4
        assert backend.get_state(scene_b)["projection"] == "orthographic"
    finally:
        backend.close()


def test_comparison_slots_are_per_page_and_generations_never_restart():
    from mat_viewer.app.callbacks_candidates import (
        begin_candidate_comparison,
        candidate_comparison_current,
        note_candidate_comparison,
    )

    class _Backend:
        def __init__(self):
            self._lock = threading.Lock()

    backend = _Backend()
    first, _existing, _old, stale = begin_candidate_comparison(
        backend, "scene", ["job", "source", "a"], client_id="page-a"
    )
    assert stale is False
    assert note_candidate_comparison(backend, "scene", first, "draw-a", client_id="page-a")
    # Another page opens the same scene with no candidate chosen.
    _gen, _existing, released, stale = begin_candidate_comparison(
        backend, "scene", None, client_id="page-b"
    )
    assert released is None and stale is False
    assert candidate_comparison_current(backend, "scene", first, client_id="page-a")
    # It chooses a different candidate. Neither page makes the other stale.
    other, _existing, superseded, stale = begin_candidate_comparison(
        backend, "scene", ["job", "source", "b"], client_id="page-b"
    )
    assert superseded is None and stale is False
    assert note_candidate_comparison(backend, "scene", other, "draw-b", client_id="page-b")
    again, bound, _old, stale = begin_candidate_comparison(
        backend, "scene", ["job", "source", "a"], seen_generation=first, client_id="page-a"
    )
    assert again == first and bound == "draw-a" and stale is False
    assert candidate_comparison_current(backend, "scene", other, client_id="page-b")
    # Clearing and choosing again never reuses a generation number.
    _gen, _existing, old_job, _stale = begin_candidate_comparison(
        backend, "scene", None, client_id="page-a"
    )
    assert old_job == "draw-a"
    renewed, existing, _old, _stale = begin_candidate_comparison(
        backend, "scene", ["job", "source", "a"], client_id="page-a"
    )
    assert existing is None
    assert renewed > max(first, other)
    assert not note_candidate_comparison(backend, "scene", first, "draw-late", client_id="page-a")


def test_anonymous_intents_do_not_queue_behind_each_other(tmp_path, monkeypatch):
    backend = _backend(tmp_path)
    release = threading.Event()
    try:
        real = backend._apply_intent_body
        entered = threading.Event()

        def slow_operate(payload, **kwargs):
            if payload.get("type") == "operate":
                entered.set()
                assert release.wait(10)
                return {"ok": True}
            return real(payload, **kwargs)

        monkeypatch.setattr(backend, "_apply_intent_body", slow_operate)

        def run(payload, sink):
            sink.append(backend.apply_intent(payload))

        operating: list = []
        blocker = threading.Thread(target=run, args=({"type": "operate", "payload": {}}, operating))
        blocker.start()
        assert entered.wait(5)
        drag: list = []
        page = threading.Thread(
            target=run, args=({"type": "set_style", "payload": {"atom_scale": 1.1}}, drag)
        )
        page.start()
        page.join(5)
        assert drag, "an anonymous intent waited behind another caller's operate"
        assert drag[0]["state"]["atom_scale"] == pytest.approx(1.1)

        # A named client still runs one intent at a time.
        entered.clear()
        named: list = []
        first = threading.Thread(
            target=run, args=({"type": "operate", "client_id": "page", "payload": {}}, named)
        )
        release.set()
        blocker.join(5)
        release.clear()
        first.start()
        assert entered.wait(5)
        queued: list = []
        second = threading.Thread(
            target=run,
            args=({"type": "set_style", "client_id": "page", "payload": {"atom_scale": 1.2}}, queued),
        )
        second.start()
        second.join(0.3)
        assert not queued
        release.set()
        first.join(5)
        second.join(5)
        assert queued and named
    finally:
        release.set()
        backend.close()


def _staged_composition(tmp_path):
    from effect_builders import f1_ordered_nonorthogonal
    from mat_viewer.effects import EffectSession
    from mat_viewer.workbench.service import ScientificWorkbench

    session = EffectSession()
    ref = session.register(f1_ordered_nonorthogonal(), structure_id="sample")
    board = ScientificWorkbench(session, tmp_path)
    return board, ref


def test_orphan_cleanup_keeps_a_reused_or_leased_blob(tmp_path):
    board, ref = _staged_composition(tmp_path)
    staged = board.stage("composition", ref)
    blob = board.artifacts._blobs / f"{staged.manifest['manifest_sha256']}.zip"
    aged = time.time() - 600
    os.utime(blob, (aged, aged))
    # A second job for the same science reuses the blob and makes it new.
    again = board.stage("composition", ref)
    assert again.manifest["manifest_sha256"] == staged.manifest["manifest_sha256"]
    assert time.time() - blob.stat().st_mtime < 60
    # Its staging lease protects it even once it is old again.
    os.utime(blob, (aged, aged))
    assert board.artifacts.cleanup_orphans(min_age_s=60) == []
    assert blob.is_file()
    assert board.artifacts.publish(again)["artifact_id"] == staged.manifest["artifact_id"]
    # Published, the catalog row protects it after the lease is gone.
    assert board.artifacts.cleanup_orphans(min_age_s=60, lease_s=0) == []
    assert blob.is_file()
    # A lease that outlived its job no longer protects an unpublished blob.
    stray = board.artifacts._blobs / f"{'ef' * 32}.zip"
    stray.write_bytes(b"stray")
    os.utime(stray, (aged, aged))
    board.artifacts._lease(stray.stem)
    assert board.artifacts.cleanup_orphans(min_age_s=60) == []
    assert board.artifacts.cleanup_orphans(min_age_s=60, lease_s=0) == [stray.name]


def test_busy_orphan_does_not_fail_a_publication(tmp_path, monkeypatch):
    board, ref = _staged_composition(tmp_path)
    staged = board.stage("composition", ref)
    orphan = board.artifacts._blobs / f"{'ab' * 32}.zip"
    orphan.write_bytes(b"orphan")
    aged = time.time() - 600
    os.utime(orphan, (aged, aged))
    real_unlink = Path.unlink

    def busy(self, *args, **kwargs):
        if self.name == orphan.name:
            raise PermissionError(32, "The process cannot access the file")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", busy)
    published = board.artifacts.publish(staged)
    assert published["artifact_id"] == staged.manifest["artifact_id"]
    assert orphan.is_file()
    monkeypatch.setattr(Path, "unlink", real_unlink)
    assert board.artifacts.cleanup_orphans(min_age_s=60) == [orphan.name]


def test_loading_a_preset_drops_queued_snapshots_of_the_old_store(tmp_path):
    backend = _backend(tmp_path)
    try:
        first = backend.active_scene_id()
        second = backend.create_scene(
            structure=backend.get_state(first)["structure"], label="Second"
        )["id"]
        backend.set_active_scene(first, broadcast=False)
        backend.patch_state({"axis_scale": 0.4}, scene_id=second, broadcast=False)
        backend.save_preset("session.json")
        backend.patch_state({"axis_scale": 0.9}, scene_id=second, broadcast=True)
        assert backend.peek_pending_state(second)["axis_scale"] == pytest.approx(0.9)
        backend.load_preset_from_path("session.json")
        assert second in backend.scene_store.scenes
        queued = backend.peek_pending_state(second)
        assert queued is None or queued["axis_scale"] == pytest.approx(0.4)
    finally:
        backend.close()


def test_older_upload_manifest_copy_does_not_replace_a_newer_one(tmp_path):
    from mat_viewer.app.upload_manifest import snapshot_upload_manifest, write_upload_manifest

    backend = _backend(tmp_path)
    try:
        with backend._lock:
            backend.upload_manifest.setdefault("uploads", {})["first"] = {"name": "first"}
            older = snapshot_upload_manifest(backend)
            backend.upload_manifest["uploads"]["second"] = {"name": "second"}
            newer = snapshot_upload_manifest(backend)
        assert write_upload_manifest(backend, newer)
        assert not write_upload_manifest(backend, older)
        on_disk = json.loads(Path(backend.upload_manifest_path).read_text(encoding="utf-8"))
        assert {"first", "second"} <= set(on_disk["uploads"])
    finally:
        backend.close()


def test_failed_upload_manifest_keeps_no_exception_text(tmp_path, monkeypatch):
    from mat_viewer.app import backend_io

    backend = _backend(tmp_path)
    digest = "d" * 64
    try:
        def broken(**_kwargs):
            raise ValueError("private parser detail")

        monkeypatch.setattr(backend_io, "build_loaded_crystal", broken)
        with backend._lock:
            backend.upload_manifest.setdefault("uploads", {})[digest] = {
                "name": "broken", "status": "pending",
            }
        backend._submit_load_job(
            "job-broken", "broken", str(tmp_path / "broken.cif"), "broken", "broken.cif", digest
        )
        backend._load_executor.shutdown(wait=True)
        record = backend.upload_manifest["uploads"][digest]
        assert record["status"] == "error"
        assert "error" not in record
        text = Path(backend.upload_manifest_path).read_text(encoding="utf-8")
        assert "private parser detail" not in text
    finally:
        backend.close(wait=False)


def test_replace_json_file_retries_a_sharing_violation_and_keeps_the_mode(tmp_path, monkeypatch):
    import stat

    path = tmp_path / "manifest.json"
    path.write_text("{}", encoding="utf-8")
    os.chmod(path, 0o644)
    before = stat.S_IMODE(os.stat(path).st_mode)
    real_replace = os.replace
    calls = []

    def sharing_violation(source, target):
        calls.append(target)
        if len(calls) < 3:
            raise PermissionError(32, "The process cannot access the file")
        return real_replace(source, target)

    monkeypatch.setattr("mat_viewer.presets.core.os.replace", sharing_violation)
    monkeypatch.setattr("mat_viewer.presets.core.time.sleep", lambda _seconds: None)
    replace_json_file(str(path), {"ok": 1})
    assert len(calls) == 3
    assert json.loads(path.read_text(encoding="utf-8")) == {"ok": 1}
    assert stat.S_IMODE(os.stat(path).st_mode) == before
    assert not list(tmp_path.glob(".atomaestro-*.tmp"))


def test_gunicorn_worker_flags_are_refused(monkeypatch):
    import sys

    from mat_viewer.app.session_limits import gunicorn_worker_count

    for key in ("WEB_CONCURRENCY", "MATTERVIS_WORKERS", "GUNICORN_WORKERS", "GUNICORN_CMD_ARGS"):
        monkeypatch.delenv(key, raising=False)
    assert gunicorn_worker_count(["-w", "4", "app:server"]) == 4
    assert gunicorn_worker_count(["-w4"]) == 4
    assert gunicorn_worker_count(["--workers=3"]) == 3
    assert gunicorn_worker_count(["--workers", "1"]) == 1
    assert gunicorn_worker_count(["--worker-class", "gthread"]) is None
    monkeypatch.setenv("GUNICORN_CMD_ARGS", "--bind 127.0.0.1:8000 --workers 2")
    with pytest.raises(RuntimeError, match="gunicorn workers=2"):
        refuse_multiworker_session()
    monkeypatch.setenv("GUNICORN_CMD_ARGS", "-w 1")
    refuse_multiworker_session()
    monkeypatch.delenv("GUNICORN_CMD_ARGS")
    monkeypatch.setattr(sys, "argv", ["/usr/bin/gunicorn", "-w", "3", "app:server"])
    with pytest.raises(RuntimeError, match="gunicorn workers=3"):
        refuse_multiworker_session()
    monkeypatch.setattr(sys, "argv", ["/usr/bin/gunicorn", "--workers=1", "app:server"])
    refuse_multiworker_session()


def test_per_page_tables_stay_bounded(tmp_path, monkeypatch, fresh_projection_tickets):
    from mat_viewer.app import projection_controls
    from mat_viewer.app.session_limits import CLIENT_TABLE_LIMIT, KeyedLocks

    monkeypatch.setattr(projection_controls, "PROJECTION_TICKET_LIMIT", 4)
    for index in range(10):
        assert accept_projection_ticket("scene", 1, client_id=f"page-{index}", generation=1)
    assert len(fresh_projection_tickets) == 4
    assert ("page-9", "scene", "1") in fresh_projection_tickets
    assert ("page-0", "scene", "1") not in fresh_projection_tickets

    locks = KeyedLocks(limit=2)
    with locks.hold("busy"):
        for index in range(5):
            with locks.hold(f"idle-{index}"):
                pass
        assert len(locks) == 2
        assert "busy" in locks._entries

    backend = _backend(tmp_path)
    try:
        for index in range(CLIENT_TABLE_LIMIT + 20):
            backend.note_session_scene(f"page-{index}", backend.active_scene_id())
        assert len(backend._session_scenes) == CLIENT_TABLE_LIMIT
    finally:
        backend.close()


def test_filled_guard_forgets_an_expired_browser():
    scenes = dict(scene_controls._browser_scenes)
    epochs = dict(scene_controls._browser_epochs)
    seen = dict(scene_controls._browser_seen)
    try:
        filled: dict = {}
        scene_controls.remember_filled_scene(filled, "gone-page", "scene-a")
        assert filled["by_client"]["gone-page"] == "scene-a"
        scene_controls._browser_seen["gone-page"] = (
            time.monotonic() - scene_controls._FENCE_CLIENT_TTL_SECONDS - 5
        )
        scene_controls.remember_filled_scene(filled, "live-page", "scene-b")
        assert "gone-page" not in filled["by_client"]
        assert filled["by_client"]["live-page"] == "scene-b"
    finally:
        for table, saved in (
            (scene_controls._browser_scenes, scenes),
            (scene_controls._browser_epochs, epochs),
            (scene_controls._browser_seen, seen),
        ):
            table.clear()
            table.update(saved)


def test_websocket_snapshot_follows_the_watched_scene(tmp_path):
    backend = _backend(tmp_path)
    try:
        first = backend.active_scene_id()
        second = backend.create_scene(
            structure=backend.get_state(first)["structure"], label="Second"
        )["id"]
        backend.set_active_scene(first, broadcast=False)
        snapshot = backend.websocket_snapshot(scene_id=second)
        assert snapshot["state"]["scene_id"] == second
        assert {row["id"] for row in snapshot["scene_catalog"]["scenes"]} >= {first, second}
        assert backend.websocket_snapshot(scene_id="gone")["state"]["scene_id"] == first
    finally:
        backend.close()


def test_extension_rollback_never_rewinds_the_scene_catalog(tmp_path, monkeypatch):
    monkeypatch.setenv("MATTERVIS_PREWARM", "0")
    from mat_viewer.app.factory import create_app

    source = Path(__file__).resolve().parents[1] / "fixtures" / "cod_1000043.cif"
    app = create_app(root_dir=str(tmp_path), preset_path=str(tmp_path / "preset.json"))
    try:
        api = app.extension_context.structures
        backend = app.crystal_backend
        real_create = backend.create_scene

        def create_then_fail(*args, **kwargs):
            real_create(*args, **kwargs)
            raise ValueError("candidate scene rejected")

        monkeypatch.setattr(backend, "create_scene", create_then_fail)
        before = backend.scene_catalog_seq()
        scenes_before = set(backend.scene_store.scenes)
        with pytest.raises(ValueError, match="candidate scene rejected"):
            api.register(source).result(30)
        assert set(backend.scene_store.scenes) == scenes_before
        # The candidate's catalog may already be on a page. The sequence moves
        # forward, and the newest catalog no longer lists the candidate.
        assert backend.scene_catalog_seq() > before + 1
        catalogs = [item for item in backend._figure_broadcasts if item.get("type") == "scene_catalog"]
        assert catalogs[-1]["scene_catalog_seq"] == backend.scene_catalog_seq()
        assert {row["id"] for row in catalogs[-1]["scenes"]} == scenes_before
    finally:
        app.close_extensions()
        app.crystal_backend.close(wait=False)