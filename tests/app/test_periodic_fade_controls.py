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
    # Untouched scene: the switch is unset (None) and resolves to on here.
    assert plain["fade_periodic_bonds"] is None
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
    # Unset survives the preset round trip as unset, explicit as explicit.
    assert backend.get_state(second)["fade_periodic_bonds"] is None
    assert fade_periodic_checklist(backend.get_state(second)) == ["on"]
    assert backend.style_for_state(restored)["fade_periodic_bonds"] is True


def test_periodic_bond_opacity_rejects_values_outside_unit_interval(backend: ViewerBackend) -> None:
    with pytest.raises(ValueError, match="periodic_bond_opacity"):
        backend.patch_state({"periodic_bond_opacity": 1.5})
    assert backend.get_state()["periodic_bond_opacity"] == pytest.approx(0.0)
    assert backend.get_state()["fade_periodic_bonds"] is None


# ── Unset switch: resolved per scene, strict cells default to off ─────────

import json  # noqa: E402

from mat_viewer.app.display_controls import (  # noqa: E402
    captured_fade_value,
    periodic_fade_notice,
    resolved_periodic_fade,
)
from mat_viewer.render.periodic_fade import (  # noqa: E402
    STRICT_CELL_FADE_NOTICE,
    plotly_periodic_fade_traces,
)

NACL = Path(__file__).parents[1] / "fixtures" / "structures" / "synthetic_nacl.cif"


@pytest.fixture
def nacl_backend(tmp_path: Path):
    local = tmp_path / ".local"
    local.mkdir(parents=True, exist_ok=True)
    (local / "catalog.local.json").write_text(
        json.dumps({"structures": {"ionic_nacl": {"cif_path": str(NACL.resolve()), "title": "ionic_nacl"}}}),
        encoding="utf-8",
    )
    viewer = ViewerBackend(preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path))
    try:
        yield viewer
    finally:
        viewer.close()


def _nacl_scene(viewer, **patch):
    scene_id = viewer.create_scene(structure="ionic_nacl", label="nacl")["id"]
    if patch:
        viewer.patch_state(patch, scene_id=scene_id, broadcast=False)
    return scene_id


def _stubs(viewer, scene_id):
    state = viewer.get_state(scene_id)
    scene = viewer.scene_for_state(state)
    return plotly_periodic_fade_traces(scene, viewer.style_for_state(state))


STRICT = {"display_mode": "unit_cell", "display_options": ["unit_cell_box", "wrap_into_cell"]}


def test_default_scene_resolves_the_unset_fade_to_on(nacl_backend):
    scene_id = _nacl_scene(nacl_backend)
    state = nacl_backend.get_state(scene_id)
    assert state["fade_periodic_bonds"] is None
    assert resolved_periodic_fade(state) is True
    assert fade_periodic_checklist(state) == ["on"]
    assert periodic_fade_notice(nacl_backend, state) is None


def test_strict_cell_with_unset_fade_draws_nothing_and_gives_the_notice(nacl_backend):
    scene_id = _nacl_scene(nacl_backend, **STRICT)
    state = nacl_backend.get_state(scene_id)
    assert state["fade_periodic_bonds"] is None
    assert nacl_backend.scene_for_state(state)["unit_cell_boundary_replicas"] is False
    assert fade_periodic_checklist(state) == []
    assert _stubs(nacl_backend, scene_id) == []
    assert periodic_fade_notice(nacl_backend, state) == STRICT_CELL_FADE_NOTICE


def test_strict_cell_with_explicit_fade_draws_stubs_without_notice(nacl_backend):
    scene_id = _nacl_scene(nacl_backend, fade_periodic_bonds=True, **STRICT)
    state = nacl_backend.get_state(scene_id)
    assert fade_periodic_checklist(state) == ["on"]
    assert _stubs(nacl_backend, scene_id)
    assert periodic_fade_notice(nacl_backend, state) is None


def test_toggled_fade_stays_explicit(nacl_backend):
    scene_id = _nacl_scene(nacl_backend)
    nacl_backend.patch_state({"fade_periodic_bonds": False}, scene_id=scene_id, broadcast=False)
    nacl_backend.patch_state({"fade_periodic_bonds": True}, scene_id=scene_id, broadcast=False)
    nacl_backend.patch_state(STRICT, scene_id=scene_id, broadcast=False)
    state = nacl_backend.get_state(scene_id)
    assert state["fade_periodic_bonds"] is True
    assert fade_periodic_checklist(state) == ["on"]
    # A sidebar capture stores a value only when the checkbox was clicked.
    assert captured_fade_value(["atom-scale-slider"], [], {"fade_periodic_bonds": None}) is None
    assert captured_fade_value(["atom-scale-slider"], [], state) is True
    assert captured_fade_value(["fade-periodic-bonds"], [], state) is False
    assert captured_fade_value(["fade-periodic-bonds"], ["on"], {}) is True


def test_display_defaults_return_the_switch_to_unset(nacl_backend):
    scene_id = _nacl_scene(nacl_backend, fade_periodic_bonds=False)
    restored = nacl_backend.restore_display_defaults(scene_id=scene_id, broadcast=False)
    assert restored["fade_periodic_bonds"] is None


def test_preset_round_trip_keeps_unset_and_explicit_apart(nacl_backend):
    unset = _nacl_scene(nacl_backend)
    explicit = _nacl_scene(nacl_backend, fade_periodic_bonds=False)
    saved = nacl_backend.save_preset(path=None)
    nacl_backend.patch_state({"fade_periodic_bonds": True}, scene_id=unset, broadcast=False)
    nacl_backend.patch_state({"fade_periodic_bonds": True}, scene_id=explicit, broadcast=False)
    nacl_backend.load_preset_from_path(saved["path"])
    assert nacl_backend.get_state(unset)["fade_periodic_bonds"] is None
    assert nacl_backend.get_state(explicit)["fade_periodic_bonds"] is False
