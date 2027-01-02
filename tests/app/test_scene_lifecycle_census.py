"""Fifty open/close cycles must not grow per-scene backend records (issue 411)."""

from __future__ import annotations

import time
from collections.abc import Sized

import pytest

from mat_viewer.app import create_app


@pytest.fixture
def backend(tmp_path, monkeypatch):
    monkeypatch.setenv("MATTERVIS_PREWARM", "0")
    app = create_app(root_dir=str(tmp_path), preset_path=str(tmp_path / "preset.json"))
    yield app.crystal_backend
    app.close_extensions()
    app.crystal_backend.close()


def _wait_for_renders(backend) -> None:
    worker = backend._render_worker
    deadline = time.monotonic() + 20
    while worker._pending_render or worker._render_futures:
        assert time.monotonic() < deadline, "render worker did not drain"
        time.sleep(0.005)


def _census(backend) -> dict[str, int]:
    owners = {"backend.": backend, "worker.": backend._render_worker, "store.": backend.scene_store}
    return {
        prefix + name: len(value)
        for prefix, owner in owners.items()
        for name, value in vars(owner).items()
        if isinstance(value, Sized) and not isinstance(value, (str, bytes))
    }


# Bounded by their own caps rather than by the number of open scenes.
_CAPPED = {
    "backend._figure_broadcasts",
    "backend._figure_broadcast_bytes",
    "backend._scene_close_undo",
    "worker._task_status",
}


@pytest.mark.parametrize("close_others", [False, True])
def test_fifty_open_close_cycles_leave_no_scene_records(backend, close_others):
    keep = backend.scene_store.active_id
    if close_others:
        backend.delete_other_scenes(keep)

    def cycle() -> None:
        scene_id = backend.duplicate_scene(keep)["id"]
        backend.patch_state({"atom_scale": 1.1}, scene_id=scene_id)
        backend.set_active_scene(scene_id)
        _wait_for_renders(backend)
        if close_others:
            backend.delete_other_scenes(keep)
        else:
            backend.delete_scene(scene_id)
            backend.set_active_scene(keep)
        _wait_for_renders(backend)

    cycle()
    baseline = _census(backend)
    for _ in range(50):
        cycle()
    after = _census(backend)

    grown = {
        name: (baseline.get(name, 0), size)
        for name, size in after.items()
        if name not in _CAPPED and size > baseline.get(name, 0)
    }
    assert not grown
    assert len(after.keys() & _CAPPED) == len(_CAPPED)
    assert after["backend._scene_close_undo"] <= 8
