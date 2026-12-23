"""The cell box is drawn by default only when a full cell is drawn."""

from __future__ import annotations

import json
import os
from argparse import Namespace
from pathlib import Path

import numpy as np
import pytest

from mat_viewer.agent import load_structure
from mat_viewer.app.factory import create_app
from mat_viewer.cli import main
from mat_viewer.render import RenderSpec, ViewSpec
from mat_viewer.render.planning import prepare_render
from mat_viewer.structure.inspect import default_show_unit_cell

ROOT = Path(__file__).resolve().parents[1]
UREA = str(ROOT / "examples/molecule_focus/urea_1008775.cif")
PARTIAL = ("formula_unit", "asymmetric_unit", "cluster")
MODES = ("unit_cell", *PARTIAL)


@pytest.mark.parametrize("mode", MODES)
def test_rule_per_display_mode_and_periodicity(mode) -> None:
    periodic = {"has_lattice": True, "pbc": [True, True, True]}
    molecule = {"has_lattice": False, "pbc": [False, False, False]}
    assert default_show_unit_cell(periodic, mode) is (mode == "unit_cell")
    assert default_show_unit_cell(molecule, mode) is False


def _boxes(plan) -> int:
    return sum(p.semantic_id == "unit-cell" for p in plan.viewports[0].primitives)


def _cli(tmp_path, capsys, *extra, source=UREA) -> dict:
    out = tmp_path / "v.png"
    code = main(["render", source, "-o", str(out), "--backend", "cpu",
                 "--width", "240", "--height", "200", "--json", *extra])
    assert code in (None, 0)
    return json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("mode", ("unit_cell", "formula_unit", "asymmetric_unit"))
def test_api_and_cli_agree_when_nothing_is_said(mode, tmp_path, capsys) -> None:
    expected = mode == "unit_cell"
    assert _cli(tmp_path, capsys, "--view", mode)["camera_fit"]["includes_cell"] is expected
    plan = prepare_render(load_structure(UREA), view=ViewSpec(display=mode))
    assert _boxes(plan) == int(expected)


@pytest.mark.parametrize("requested", (True, False))
@pytest.mark.parametrize("mode", ("unit_cell", "formula_unit"))
def test_explicit_requests_win(mode, requested, tmp_path, capsys) -> None:
    flag = "--show-cell" if requested else "--no-cell"
    payload = _cli(tmp_path, capsys, "--view", mode, flag)
    assert payload["camera_fit"]["includes_cell"] is requested
    plan = prepare_render(
        load_structure(UREA),
        view=ViewSpec(display=mode),
        render=RenderSpec(show_cell=requested),
    )
    assert _boxes(plan) == int(requested)


@pytest.mark.parametrize("source", (
    "examples/molecule_focus/urea_1008775.cif",
    "docs/images/showcase_petn_h.cif",
    "tests/fixtures/structures/synthetic_triclinic.cif",
    "benchmarks/structures/low_symmetry.cif",
))
@pytest.mark.parametrize("mode", ("unit_cell", "formula_unit", "asymmetric_unit"))
def test_hiding_the_box_keeps_the_crystal_view(source, mode, tmp_path, capsys) -> None:
    views = []
    for flag in ("--show-cell", "--no-cell"):
        payload = _cli(tmp_path, capsys, "--view", mode, flag, source=str(ROOT / source))
        views.append(payload["camera_fit"]["viewpoint"])
    shown, hidden = views
    assert hidden["strategy"] == "axis_tilt"
    assert (shown["axis"], shown["sense"], shown["vertical"]) == (
        hidden["axis"], hidden["sense"], hidden["vertical"])
    np.testing.assert_allclose(shown["direction"], hidden["direction"])


@pytest.mark.parametrize("source, count", (
    ("tests/fixtures/structures/synthetic_nacl.cif", 8),  # P1: listed is all sites
    ("examples/molecule_focus/urea_1008775.cif", 5),
))
def test_show_cell_only_adds_the_box_to_the_asymmetric_unit(source, count) -> None:
    structure = load_structure(str(ROOT / source))
    plans = [
        prepare_render(structure, view=ViewSpec(display="asymmetric_unit"),
                       render=RenderSpec(show_cell=requested))
        for requested in (False, True)
    ]
    atoms = [
        sorted(tuple(p.metadata["_raster_center"]) for p in plan.viewports[0].primitives
               if p.metadata.get("kind") == "atom")
        for plan in plans
    ]
    assert len(atoms[0]) == count
    np.testing.assert_allclose(atoms[0], atoms[1])
    assert [_boxes(plan) for plan in plans] == [0, 1]


def test_tui_box_follows_the_display_mode() -> None:
    from mat_viewer.tui.controller import TerminalViewController

    for mode, expected in (("auto", True), ("formula_unit", False), ("asymmetric_unit", False)):
        view = TerminalViewController.from_file(UREA, display_mode=mode)
        assert view.state.display.show_cell is expected
    forced = TerminalViewController.from_file(UREA, display_mode="formula_unit", show_cell=True)
    assert forced.state.display.show_cell is True


@pytest.fixture
def dash_backend(tmp_path):
    def build(style=None):
        preset = tmp_path / "preset.json"
        if style is not None:
            preset.write_text(json.dumps({"style": style}), encoding="utf-8")
        app = create_app(preset_path=str(preset), root_dir=str(tmp_path), cif_paths=[UREA])
        backend = app.crystal_backend
        backend.test_client = app.server.test_client()
        built.append(backend)
        return backend

    built = []
    yield build
    for backend in built:
        backend.close(wait=False)


def _drawn(backend) -> bool:
    state = backend.get_state()
    token = "unit_cell_box" in state["display_options"]
    assert backend.style_for_state(state)["show_unit_cell"] is token
    return token


def _set(backend, kind, **payload) -> None:
    backend.apply_intent({"type": kind, "payload": payload})


def test_dash_box_follows_the_mode_until_the_user_chooses(dash_backend) -> None:
    backend = dash_backend()
    assert backend.get_state()["display_mode"] == "formula_unit"
    assert not _drawn(backend)
    _set(backend, "set_style", display_mode="unit_cell")
    assert _drawn(backend) and backend.get_state()["show_unit_cell"] is None
    _set(backend, "set_style", display_mode="formula_unit")
    assert not _drawn(backend)

    # Turning it on is a choice; it now persists across modes.
    options = backend.get_state()["display_options"]
    _set(backend, "set_style", display_options=[*options, "unit_cell_box"])
    assert _drawn(backend) and backend.get_state()["show_unit_cell"] is True
    figure, _ = backend.figure_for_state(backend.get_state())  # formula unit
    assert any(t.name == "unit-cell-box" and t.visible is not False for t in figure.data)
    for mode in ("unit_cell", "asymmetric_unit", "formula_unit"):
        _set(backend, "set_style", display_mode=mode)
        assert _drawn(backend)
    _set(backend, "set_style", display_mode="cluster")
    assert backend.style_for_state(backend.get_state())["show_unit_cell"] is False

    _set(backend, "set_style", display_mode="unit_cell")
    _set(backend, "set_style", show_unit_cell=False)
    for mode in ("formula_unit", "unit_cell"):
        _set(backend, "set_style", display_mode=mode)
        assert not _drawn(backend)


@pytest.mark.parametrize("value", (True, False))
def test_dash_preset_value_wins_and_automatic_is_saved_as_automatic(
    value, dash_backend, tmp_path
) -> None:
    backend = dash_backend({"show_unit_cell": value})
    for mode in ("formula_unit", "unit_cell"):
        _set(backend, "set_style", display_mode=mode)
        assert _drawn(backend) is value

    fresh = dash_backend({})
    saved = json.loads(Path(fresh.save_preset()["path"]).read_text())
    assert saved["style"]["show_unit_cell"] is None


def test_dash_mode_selector_repaints_the_checkbox(dash_backend, monkeypatch) -> None:
    """Through the sidebar callback: the box follows the selector, both ways."""
    from types import SimpleNamespace

    from mat_viewer.app import callbacks_state
    from mat_viewer.app.scene_controls import (
        _POLL_CLIENT_CONTROL_INDEX,
        _scene_control_values,
        _scene_controls_stamp,
    )

    backend = dash_backend()
    callbacks = {}
    registry = SimpleNamespace(
        callback=lambda *a, **k: lambda fn: callbacks.setdefault(fn.__name__, fn)
    )
    callbacks_state.register_state_callbacks(registry, backend)
    monkeypatch.setattr(
        callbacks_state,
        "callback_context",
        SimpleNamespace(triggered=[{"prop_id": "display-mode-selector.value"}]),
    )
    for mode, expected in (("unit_cell", True), ("formula_unit", False)):
        state = backend.get_state()
        values = list(_scene_control_values(state))
        stamp = _scene_controls_stamp(state, values)
        controls = [values[index] for index in _POLL_CLIENT_CONTROL_INDEX]
        controls[0] = mode
        _state, checklist, _stamp = callbacks["capture_state"](state["scene_id"], *controls, stamp)
        assert ("unit_cell_box" in checklist) is expected
        assert _drawn(backend) is expected
        assert backend.get_state()["show_unit_cell"] is None


@pytest.mark.parametrize("mode, stored, expected", [
    ("formula_unit", True, False),  # the old checkbox was disabled here
    ("unit_cell", True, True),
    ("unit_cell", False, False),  # an uncheck in Unit cell was a choice
])
def test_dash_scene_saved_before_the_choice_was_stored(mode, stored, expected, dash_backend) -> None:
    backend = dash_backend()
    scene = backend.scene_store.get(backend.active_scene_id())
    options = ["hydrogens", "unit_cell_box"] if stored else ["hydrogens"]
    scene.state_patch = {"display_mode": mode, "display_options": options}
    backend.current_state = backend.scene_state(scene.id)
    assert _drawn(backend) is expected


def test_rest_write_naming_mode_and_checklist_keeps_the_box_off(dash_backend) -> None:
    backend = dash_backend()
    response = backend.test_client.post(
        "/api/v2/state",
        json={"display_mode": "unit_cell", "display_options": ["axes"]},
    )
    assert response.status_code == 200
    assert not _drawn(backend)
    assert backend.get_state()["show_unit_cell"] is False


def _extxyz(tmp_path) -> str:
    from ase.build import bulk
    from ase.io import write

    path = tmp_path / "nacl.extxyz"
    write(path, bulk("NaCl", "rocksalt", a=5.64, cubic=True))
    return str(path)


NACL = str(ROOT / "tests/fixtures/structures/synthetic_nacl.cif")


@pytest.mark.parametrize(
    ("source", "view", "lead"),
    [
        ("nacl", "asymmetric_unit", "This file is P1:"),
        ("extxyz", "asymmetric_unit", "This input carries no symmetry:"),
        ("urea", "asymmetric_unit", None),
        ("nacl", "unit_cell", None),
        ("nacl", "formula_unit", None),
    ],
)
def test_render_reports_an_asymmetric_unit_that_is_the_whole_cell(
    source, view, lead, tmp_path, capsys, recwarn
) -> None:
    path = {"nacl": NACL, "urea": UREA, "extxyz": _extxyz(tmp_path)}[source]
    payload = _cli(tmp_path, capsys, "--view", view, source=path)
    assert not [w for w in recwarn if "asymmetric" in str(w.message)]
    if lead is None:
        assert "notices" not in payload
        return
    (notice,) = payload["notices"]
    assert notice["code"] == "asymmetric_unit_is_full_cell"
    assert notice["message"].startswith(lead)
    assert "Use the unit_cell view" in notice["message"]


def test_dash_status_bar_shows_and_clears_the_full_cell_notice(tmp_path) -> None:
    app = create_app(
        preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path), cif_paths=[NACL]
    )
    backend = app.crystal_backend
    try:
        refresh = next(
            item["callback"].__wrapped__
            for key, item in app.callback_map.items()
            if "mv-status-notice" in key
        )

        def notice(mode):
            _set(backend, "set_style", display_mode=mode)
            state = backend.get_state()
            return refresh(state, None, None)[4]

        assert notice("asymmetric_unit").startswith("This file is P1:")
        assert "Use the Unit cell view" in notice("asymmetric_unit")
        assert notice("unit_cell") == ""
        assert notice("formula_unit") == ""
    finally:
        backend.close(wait=False)
