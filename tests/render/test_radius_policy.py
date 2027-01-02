"""One element table and one rule for every drawn atom sphere.

The reference radius is MolCrysKit's van der Waals radius. Each
representation draws a fixed multiple of it times ``atom_scale``; the only
floor is the bond radius (or an explicit ``min_atom_radius``), the same for
every element; ``stick`` draws every atom at the bond radius.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from mat_viewer.config import atom_radius, reload_config, vdw_radius
from mat_viewer.config.colors import ATOM_RADIUS
from mat_viewer.render import radius as radius_module
from mat_viewer.render.radius import (
    BALL_REFERENCE_SCALE,
    BALL_STICK_REFERENCE_SCALE,
    REFERENCE_RADIUS_SCALES,
    SPACE_FILLING_REFERENCE_SCALE,
    display_sphere_radius,
    rendered_atom_radius,
)

SPHERES = ("ball_stick", "ball", "space_filling", "vdw")
ELEMENTS = ("H", "C", "N", "O", "S", "Cl", "Na", "Fe", "Pb", "I")
TABLE = [symbol for symbol in ATOM_RADIUS if symbol != "default"]


def test_scales_live_in_one_place():
    assert REFERENCE_RADIUS_SCALES["ball_stick"] == BALL_STICK_REFERENCE_SCALE == 0.20
    assert REFERENCE_RADIUS_SCALES["ball"] == BALL_REFERENCE_SCALE == 0.35
    assert REFERENCE_RADIUS_SCALES["space_filling"] == SPACE_FILLING_REFERENCE_SCALE == 1.0
    assert REFERENCE_RADIUS_SCALES["vdw"] == 1.0
    assert not hasattr(radius_module, "HYDROGEN_RADIUS_BOND_FACTOR")
    assert not hasattr(radius_module, "COORDINATION_RADIUS_BOND_FACTOR")


def test_reference_table_is_the_molcrys_van_der_waals_table():
    for symbol in ELEMENTS:
        assert atom_radius(symbol) == pytest.approx(vdw_radius(symbol))


@pytest.mark.parametrize("representation", SPHERES)
def test_drawn_radius_is_monotone_in_the_table_radius(representation):
    pairs = sorted(
        (ATOM_RADIUS[symbol], rendered_atom_radius(element=symbol, representation=representation))
        for symbol in TABLE
    )
    drawn = [value for _, value in pairs]
    assert drawn == sorted(drawn)
    hydrogen = rendered_atom_radius(element="H", representation=representation)
    assert all(hydrogen <= value + 1e-12 for value in drawn)


@pytest.mark.parametrize("representation", SPHERES)
def test_the_floor_is_the_bond_radius_for_every_element(representation):
    for symbol in ELEMENTS:
        tiny = rendered_atom_radius(
            element=symbol, representation=representation, stored_radius=0.01, bond_radius=0.22
        )
        assert tiny == pytest.approx(0.22)
        drawn = rendered_atom_radius(element=symbol, representation=representation, bond_radius=0.22)
        assert drawn == pytest.approx(max(0.22, REFERENCE_RADIUS_SCALES[representation] * ATOM_RADIUS[symbol]))


def test_stick_draws_every_atom_at_the_bond_radius():
    for symbol in ELEMENTS:
        assert rendered_atom_radius(element=symbol, representation="stick", bond_radius=0.11) == 0.11


def test_atom_scale_multiplies_before_the_floor_and_min_atom_radius_replaces_it():
    base = rendered_atom_radius(element="C", representation="ball_stick")
    assert rendered_atom_radius(element="C", representation="ball_stick", atom_scale=1.5) == pytest.approx(1.5 * base)
    # 0.2 x 0.20 x 1.20 Å is below the bond radius, so the floor wins.
    assert rendered_atom_radius(element="H", representation="ball_stick", atom_scale=0.2) == pytest.approx(0.15)
    # An explicit floor applies to every element and replaces the bond radius.
    for symbol in ("H", "C", "Fe"):
        assert rendered_atom_radius(
            element=symbol, representation="ball_stick", atom_scale=0.2, min_atom_radius=0.05
        ) == pytest.approx(max(0.05, 0.2 * 0.20 * ATOM_RADIUS[symbol]))
        assert rendered_atom_radius(
            element=symbol, representation="ball_stick", min_atom_radius=0.6
        ) == pytest.approx(0.6)


def test_user_config_overrides_the_table_for_named_elements_only():
    reload_config(overrides={"colors": {"atom_radius": {"C": 2.5}}})
    try:
        assert rendered_atom_radius(element="C", representation="ball_stick") == pytest.approx(0.5)
        assert rendered_atom_radius(element="O", representation="ball_stick") == pytest.approx(0.20 * 1.52)
    finally:
        reload_config("__missing_config__.toml")
    assert rendered_atom_radius(element="C", representation="ball_stick") == pytest.approx(0.34)


def test_a_stored_atom_radius_overrides_the_table_for_that_atom():
    atom = {"elem": "C", "cart": [0.0, 0.0, 0.0], "atom_radius": 2.5}
    assert display_sphere_radius(atom, {"style": "ball_stick"}) == pytest.approx(0.5)
    assert display_sphere_radius(atom, {"style": "vdw"}) == pytest.approx(2.5)
    grouped = {**atom, "_render_style": "ball"}
    assert display_sphere_radius(grouped, {"style": "ball_stick"}) == pytest.approx(0.35 * 2.5)


def _plan_radius(element, representation, bond_radius):
    from mat_viewer.render.planning import prepare_render

    plan = prepare_render(
        {"draw_atoms": [{"elem": element, "label": "X1", "cart": [0.0, 0.0, 0.0]}], "bonds": []},
        render={"representation": representation, "bond_radius": bond_radius, "show_cell": False,
                "sphere_detail": (12, 24)},
    )
    primitive = next(p for p in plan.primitives if p.metadata.get("kind") == "atom")
    centre = np.mean(primitive.vertices, axis=0)
    return float(np.max(np.linalg.norm(primitive.vertices - centre, axis=1)))


def _legacy_radius(element, representation, bond_radius):
    from mat_viewer.loader import build_empty_bundle
    from mat_viewer.renderer import build_figure

    scene = build_empty_bundle().scene
    scene["draw_atoms"] = [{
        "label": "X1", "elem": element, "cart": [0.0, 0.0, 0.0], "atom_radius": atom_radius(element),
        "color": "#555555", "color_light": "#888888", "is_minor": False, "occ": 1.0,
    }]
    scene["bonds"] = []
    style = {"material": "mesh", "style": representation, "disorder": "none", "atom_scale": 1.0,
             "bond_radius": bond_radius, "show_axes": False, "show_labels": False, "topology_enabled": False}
    figure = build_figure(scene, style, include_interaction_traces=False)
    meshes = [t for t in figure.data if (t.meta or {}).get("mv_role") == "atom" and t.type == "mesh3d"]
    points = np.column_stack([meshes[0].x, meshes[0].y, meshes[0].z])
    return float(np.max(np.linalg.norm(points, axis=1)))


@pytest.mark.parametrize("element", ("H", "C", "Cl", "Fe"))
@pytest.mark.parametrize(("representation", "bonded"), (("ball_stick", True), ("ball", False)))
def test_renderplan_legacy_traces_and_batch_kernel_draw_the_same_radius(element, representation, bonded):
    from ase.data import atomic_numbers

    from mat_viewer.render.cpu.batch import element_style_tables

    bond_radius = 0.15
    expected = rendered_atom_radius(element=element, representation=representation, bond_radius=bond_radius)
    assert _plan_radius(element, representation, bond_radius) == pytest.approx(expected, rel=1e-3)
    assert _legacy_radius(element, representation, bond_radius) == pytest.approx(expected, rel=1e-3)
    _colors, radii = element_style_tables(1.0, representation=representation, bond_radius=bond_radius)
    assert float(radii[atomic_numbers[element]]) == pytest.approx(expected, rel=1e-6)


def test_webgl_model_ships_the_drawn_radius_and_the_bond_radius():
    from mat_viewer.render import webgl

    atoms = [
        {"elem": "H", "label": "H1", "cart": [0.0, 0.0, 0.0], "atom_radius": atom_radius("H")},
        {"elem": "Cl", "label": "Cl1", "cart": [2.0, 0.0, 0.0], "atom_radius": atom_radius("Cl")},
    ]
    style = {"style": "ball_stick", "atom_scale": 1.0, "bond_radius": 0.12}
    backend = SimpleNamespace(
        get_state=lambda key: {"style": "ball_stick", "structure": "s", "display_options": []},
        scene_for_state=lambda state: {"draw_atoms": atoms, "bonds": []},
        style_for_state=lambda state, scene=None: style,
        get_camera=lambda key: {},
    )
    model = webgl.viewport_model(backend, "a")
    assert model["bond_radius"] == pytest.approx(0.12)
    assert model["atoms"][0][7] == pytest.approx(0.24)
    assert model["atoms"][1][7] == pytest.approx(0.35)
    script = (webgl.Path(webgl.__file__).with_name("assets") / "crystal_gl.js").read_text(encoding="utf8")
    assert "const r=a[7];" in script and "b[9]??s.bond_radius" in script
    assert ".087" not in script and ".47:" not in script


def test_webgl_model_radii_match_the_render_plan_under_group_overrides():
    import re

    from mat_viewer.render import webgl
    from mat_viewer.render.planning import prepare_render

    atoms = [
        {"elem": "C", "label": "C1", "cart": [0.0, 0.0, 0.0], "atom_radius": atom_radius("C")},
        {"elem": "O", "label": "O1", "cart": [1.4, 0.0, 0.0], "atom_radius": atom_radius("O")},
        {"elem": "H", "label": "H1", "cart": [-1.1, 0.0, 0.0], "atom_radius": atom_radius("H")},
    ]
    bonds = [
        {"i": i, "j": j, "start": atoms[i]["cart"], "end": atoms[j]["cart"]}
        for i, j in ((0, 1), (0, 2))
    ]
    atom_groups = [{"selector": {"elements": ["O"]}, "style": "stick"}]
    bond_groups = [{"selector": {"between_elements": ["C", "O"]}, "radius_scale": 2.0}]
    style = {
        "style": "ball_stick", "atom_scale": 1.0, "bond_radius": 0.12,
        "atom_groups": atom_groups, "bond_groups": bond_groups,
    }
    backend = SimpleNamespace(
        get_state=lambda key: {"style": "ball_stick", "structure": "s", "display_options": []},
        scene_for_state=lambda state: {"draw_atoms": atoms, "bonds": bonds},
        style_for_state=lambda state, scene=None: style,
        get_camera=lambda key: {},
    )
    model = webgl.viewport_model(backend, "a")
    plan = prepare_render(
        {"draw_atoms": atoms, "bonds": bonds},
        atom_groups=atom_groups,
        bond_groups=bond_groups,
        render={"representation": "ball_stick", "bond_radius": 0.12, "show_cell": False},
    )
    sphere, stick = {}, {}
    for primitive in plan.primitives:
        kind, _, key = primitive.semantic_id.partition(":")
        if kind == "atom":
            centre = np.mean(primitive.vertices, axis=0)
            radius = np.linalg.norm(primitive.vertices - centre, axis=1).max()
            sphere[key.split(":")[0]] = float(radius)
        elif kind == "bond":
            ends = key.split(":")[1]
            i, j = map(int, ends.split("-")[:2])
            start = np.asarray(atoms[i]["cart"])
            axis = np.asarray(atoms[j]["cart"]) - start
            axis /= np.linalg.norm(axis)
            offset = primitive.vertices - start
            radial = np.linalg.norm(offset - np.outer(offset @ axis, axis), axis=1)
            stick[f"{i}-{j}"] = max(stick.get(f"{i}-{j}", 0.0), float(radial.max()))
    for index, site in enumerate(model["atoms"]):
        assert site[7] == pytest.approx(sphere[str(index)], rel=1e-3)
    for link in model["bonds"]:
        assert link[9] == pytest.approx(stick[f"{link[6]}-{link[7]}"], rel=1e-3)
    assert [link[9] for link in model["bonds"]] == pytest.approx([0.24, 0.12])
    script = (webgl.Path(webgl.__file__).with_name("assets") / "crystal_gl.js").read_text(encoding="utf8")
    # Every tube radius comes from the payload; the script holds no radius literal.
    for call in re.findall(r"line\((?:cell|edges|sticks),[^;]*;", script):
        assert re.match(r"line\(\w+,\w+,\w+,(s\.cell_radius|s\.edge_radius|r),", call), call
