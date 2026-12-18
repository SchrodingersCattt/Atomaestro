"""Workbench controls for display-only periodic bond fade persist per scene."""

from __future__ import annotations

from pathlib import Path

import pytest

from mat_viewer.app import ViewerBackend
from mat_viewer.app.scene_controls import (
    _POLL_CLIENT_CONTROL_INDEX,
    _scene_control_values,
    displayed_periodic_bond_opacity,
    fade_periodic_checklist,
)


@pytest.fixture
def backend(tmp_path: Path):
    viewer = ViewerBackend(preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path))
    try:
        yield viewer
    finally:
        viewer.close()


def test_periodic_fade_is_per_scene_and_survives_preset_reload(backend: ViewerBackend) -> None:
    first = backend.active_scene_id()
    structure = backend.get_state(first)["structure"]
    second = backend.create_scene(structure=structure, label="plain")["id"]
    backend.patch_state(
        {"fade_periodic_bonds": True, "periodic_bond_opacity": 0.25},
        scene_id=first,
    )

    faded = backend.get_state(first)
    plain = backend.get_state(second)
    assert faded["fade_periodic_bonds"] is True
    assert faded["periodic_bond_opacity"] == pytest.approx(0.25)
    assert plain["fade_periodic_bonds"] is True
    assert plain["periodic_bond_opacity"] == pytest.approx(0.0)
    style = backend.style_for_state(faded)
    assert style["fade_periodic_bonds"] is True
    assert style["periodic_bond_opacity"] == pytest.approx(0.25)

    values = _scene_control_values(faded)
    assert values[_POLL_CLIENT_CONTROL_INDEX[-2]] == fade_periodic_checklist(faded) == ["on"]
    assert values[_POLL_CLIENT_CONTROL_INDEX[-1]] == pytest.approx(0.25)
    assert displayed_periodic_bond_opacity(faded) == pytest.approx(0.25)
    assert fade_periodic_checklist(plain) == ["on"]

    backend.patch_state({"fade_periodic_bonds": False}, scene_id=first)
    kept = backend.get_state(first)
    assert kept["fade_periodic_bonds"] is False
    assert kept["periodic_bond_opacity"] == pytest.approx(0.25)

    backend.patch_state(
        {"fade_periodic_bonds": True, "periodic_bond_opacity": 0.25},
        scene_id=first,
    )
    saved = backend.save_preset(path=None)
    backend.patch_state(
        {"fade_periodic_bonds": False, "periodic_bond_opacity": 0.0},
        scene_id=first,
    )
    backend.load_preset_from_path(saved["path"])

    restored = backend.get_state(first)
    assert restored["fade_periodic_bonds"] is True
    assert restored["periodic_bond_opacity"] == pytest.approx(0.25)
    assert backend.get_state(second)["fade_periodic_bonds"] is True
    assert backend.style_for_state(restored)["fade_periodic_bonds"] is True


def test_periodic_bond_opacity_rejects_values_outside_unit_interval(backend: ViewerBackend) -> None:
    with pytest.raises(ValueError, match="periodic_bond_opacity"):
        backend.patch_state({"periodic_bond_opacity": 1.5})
    assert backend.get_state()["periodic_bond_opacity"] == pytest.approx(0.0)
    assert backend.get_state()["fade_periodic_bonds"] is True
