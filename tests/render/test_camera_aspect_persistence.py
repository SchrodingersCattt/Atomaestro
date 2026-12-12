from __future__ import annotations

import math
from pathlib import Path

import pytest

from mat_viewer.app.dash_impl import ViewerBackend
from mat_viewer.loader import build_loaded_crystal
from mat_viewer.render.viewport import _plotly_camera_from_scene


# DAP-4 is a committed multi-fragment cell. A two-atom P1 fixture has
# the same contents in formula-unit and unit-cell views, so a display
# change would not drop the stored camera.
CELL_CIF = Path("scripts/data/DAP-4.cif")
# The display-signature reset below is the contract this file pinned
# before its private fixture went missing. Current ``patch_state`` keeps
# the camera instead. Which one is right is a camera/display-state
# decision, so the old expectation stays as a strict xfail.
_CAMERA_RESET_DECISION = (
    "open follow-up decision (camera/display state owners, PR #392 handoff): "
    "patch_state keeps the stored camera and camera_revision on a display-mode "
    "change; this pre-skip contract expects the camera dropped and the revision "
    "bumped. Remove this marker if the reset is restored, or delete the test if "
    "keeping the camera is confirmed."
)


def _backend() -> ViewerBackend:
    backend = ViewerBackend(
        preset_path=str(Path(".local") / "missing-test-preset.json"),
        names=[],
    )
    backend.bundles["DAP-4"] = build_loaded_crystal(
        name="DAP-4",
        cif_path=str(CELL_CIF),
        title="DAP-4",
    )
    backend.catalog["DAP-4"] = {"path": str(CELL_CIF), "title": "DAP-4"}
    backend.structure_names = ["DAP-4"]
    # Keep tests independent of any persisted interactive scene tab.
    backend.scene_store.active_id = None
    backend.current_state = backend.default_state("DAP-4")
    backend.current_state["display_mode"] = "formula_unit"
    return backend


def _camera_close(actual: dict, expected: dict, *, tol: float = 1e-9) -> bool:
    for group in ("eye", "center", "up"):
        for axis in ("x", "y", "z"):
            if not math.isclose(
                float(actual.get(group, {}).get(axis, 0.0)),
                float(expected.get(group, {}).get(axis, 0.0)),
                rel_tol=tol,
                abs_tol=tol,
            ):
                return False
    actual_projection = (actual.get("projection") or {}).get("type")
    expected_projection = (expected.get("projection") or {}).get("type")
    return actual_projection == expected_projection


def test_plain_camera_patch_preserves_camera():
    backend = _backend()
    custom_camera = {
        "eye": {"x": 0.2, "y": 1.4, "z": 1.1},
        "center": {"x": 0.0, "y": 0.0, "z": 0.0},
        "up": {"x": 0.0, "y": 0.0, "z": 1.0},
        "projection": {"type": "perspective"},
    }

    state = backend.patch_state({"camera": custom_camera}, broadcast=False)
    fig, _ = backend.figure_for_state(state)

    actual = fig.layout.scene.camera.to_plotly_json()
    assert _camera_close(actual, custom_camera)
    assert state["camera"] == custom_camera


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=_CAMERA_RESET_DECISION)
def test_display_signature_change_drops_stored_camera():
    backend = _backend()
    custom_camera = {
        "eye": {"x": 0.2, "y": 1.4, "z": 1.1},
        "center": {"x": 0.0, "y": 0.0, "z": 0.0},
        "up": {"x": 0.0, "y": 0.0, "z": 1.0},
        "projection": {"type": "perspective"},
    }
    with_camera = backend.patch_state({"camera": custom_camera}, broadcast=False)
    previous_revision = int(with_camera.get("camera_revision", 0) or 0)

    state = backend.patch_state({"display_mode": "unit_cell"}, broadcast=False)
    assert state["display_mode"] == "unit_cell"
    # State first: with the current behavior this is the expected failure.
    assert state["camera"] is None
    assert int(state.get("camera_revision", 0) or 0) == previous_revision + 1

    fig, _ = backend.figure_for_state(state)
    scene = backend.scene_for_state(state)
    expected = _plotly_camera_from_scene(
        scene,
        backend.style_for_state(state, scene=scene),
    )
    actual = fig.layout.scene.camera.to_plotly_json()
    assert not _camera_close(actual, custom_camera)
    assert _camera_close(actual, expected)

