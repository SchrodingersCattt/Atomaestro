"""Flat ORTEP under the final-commit camera transport (issue #411, WP2).

Flat ORTEP keys its figure body on the camera, so every stored camera is a
new raster. ``camera_commit.js`` sends one merged pose per gesture or wheel
burst; this file checks the server side of that pose: it is stored on its
own scene, it asks for exactly one ORTEP rebuild, and a pose held from
before a Reset loses to the Reset.
"""

from __future__ import annotations

from pathlib import Path

from mat_viewer.app import ViewerBackend, _camera_store_payload, _persist_relayout_camera


FINAL_POSE = {
    "eye": {"x": 1.3, "y": 1.2, "z": 1.1},
    "center": {"x": 0.0, "y": 0.0, "z": 0.0},
    "up": {"x": 0.0, "y": 0.0, "z": 1.0},
    "projection": {"type": "orthographic"},
}
HELD_POSE = {
    "eye": {"x": 0.4, "y": 1.9, "z": 0.7},
    "center": {"x": 0.0, "y": 0.0, "z": 0.0},
    "up": {"x": 0.0, "y": 0.0, "z": 1.0},
    "projection": {"type": "orthographic"},
}
RESET_POSE = {
    "eye": {"x": 1.6, "y": 1.6, "z": 1.6},
    "center": {"x": 0.0, "y": 0.0, "z": 0.0},
    "up": {"x": 0.0, "y": 0.0, "z": 1.0},
    "projection": {"type": "orthographic"},
}


def _capture(scene_id: str, state: dict, camera: dict) -> dict:
    return {
        "scene_id": scene_id,
        "scene_generation": state["scene_generation"],
        "camera_revision": state["camera_revision"],
        "relayout": {"scene.camera": camera},
        "seq": 1,
    }


def test_flat_ortep_final_commit_rebuilds_once_and_loses_to_reset(tmp_path: Path, monkeypatch):
    backend = ViewerBackend(preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path))
    try:
        # The queue's pose is what is under test, not the refit policy or
        # the raster itself.
        backend._render_worker.request_figure_build = lambda *args, **kwargs: False
        monkeypatch.setattr(
            backend, "camera_that_frames", lambda state, camera, **kwargs: (camera, False)
        )
        scene_id = backend.active_scene_id()
        backend.patch_state({"material": "flat", "style": "ortep"}, scene_id=scene_id, broadcast=False)
        before = backend.get_state(scene_id)
        store = _camera_store_payload(scene_id, before.get("camera"))

        result = _persist_relayout_camera(
            backend,
            _capture(scene_id, before, FINAL_POSE),
            store,
            now=10.0,
            last_commit=0.0,
            min_interval_s=0.25,
        )
        assert result is not None
        assert result["scene_id"] == scene_id
        # Flat ORTEP hands the state back so the image is rebuilt for the
        # committed pose: one commit, one rebuild.
        assert result["agent_state"] is not None
        assert result["agent_state"]["camera"]["eye"]["x"] == FINAL_POSE["eye"]["x"]
        after = backend.get_state(scene_id)
        assert after["camera"]["eye"] == FINAL_POSE["eye"]
        assert after["camera_revision"] == before["camera_revision"]

        # A pose the browser still held from before a Reset is rejected by
        # the revision fence and does not ask for another ORTEP raster. This
        # is the write ``camera_action("reset")`` makes: a camera with the
        # next camera revision.
        backend.patch_state(
            {"camera": RESET_POSE, "camera_revision": int(after["camera_revision"]) + 1},
            scene_id=scene_id,
            broadcast=False,
        )
        reset = backend.get_state(scene_id)
        assert reset["camera_revision"] > before["camera_revision"]
        stale = _persist_relayout_camera(
            backend,
            _capture(scene_id, after, HELD_POSE),
            store,
            now=20.0,
            last_commit=10.0,
            min_interval_s=0.25,
        )
        assert stale is not None and stale.get("repaint") is True
        assert stale["agent_state"] is None
        assert backend.get_state(scene_id)["camera"] == reset["camera"]
    finally:
        backend.close()
