"""The CIF scene adapter and the agent loader plan the same structure (#286).

``build_scene_from_cif`` -> ``prepare_render`` and ``load_structure`` ->
``prepare_render`` must draw the same source sites, the same MolCrysKit bond
records with the same signed periodic image shifts, and the same opacity for
loader-confirmed disorder. Rows are keyed by source identity, not draw order.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

import mat_viewer.loader as loader_api
from mat_viewer.agent import load_structure, prepare_render
from mat_viewer.render.cpu.raster import render_rgba
from mat_viewer.scene import build_scene_from_cif

pytestmark = pytest.mark.filterwarnings("ignore:Structure contains disorder:UserWarning")

FIXTURES = Path(__file__).parents[1] / "fixtures"
# Synthetic cells, none of them published structures:
# - P1 C-O whose two disordered O alternatives cross the a face, plus one H;
# - P21/c split C-O that crosses the a face after symmetry expansion;
# - P1 cation with two disordered orientations around an ordered N.
STRUCTURES = (
    "synthetic_boundary_disorder.cif",
    "synthetic_scope_disorder.cif",
    "synthetic_disordered_cation.cif",
)
# (display mode, unit-cell boundary replicas). ``False`` is the strict cell.
VIEWS = (("cluster", True), ("unit_cell", True), ("unit_cell", False))


@pytest.fixture(scope="module")
def entries():
    """Build each scene and each loaded structure once for the module."""
    loaded: dict[str, object] = {}
    scenes: dict[tuple[str, str, bool], dict] = {}

    def get(name: str, mode: str, replicas: bool):
        path = FIXTURES / name
        if name not in loaded:
            loaded[name] = load_structure(path)
        key = (name, mode, replicas)
        if key not in scenes:
            scenes[key] = build_scene_from_cif(
                name=path.stem,
                title="",
                cif_path=str(path),
                display_mode=mode,
                show_hydrogen=True,
                include_boundary_replicas=replicas,
            )
        return scenes[key], loaded[name]

    return get


def _plans(entries, name, mode, replicas, *, disorder="opacity", show_hydrogen=True):
    scene, structure = entries(name, mode, replicas)
    assert scene["display_mode"] == mode
    assert scene["unit_cell_boundary_replicas"] is replicas
    view = {"display": mode, "include_boundary_replicas": replicas}
    spec = {
        "representation": "ball_stick",
        "disorder": disorder,
        "show_hydrogen": show_hydrogen,
        "show_cell": False,
        "sphere_detail": (5, 8),
        "width": 96,
        "height": 80,
        "scale": 1,
        "background": (0, 0, 0, 0),
    }
    return (
        prepare_render(scene, view=view, render_spec=spec),
        prepare_render(structure, view=view, render_spec=spec),
    )


def _kind(plan, kind):
    return [p for p in plan.primitives if p.metadata.get("kind") == kind]


def _endpoint(meta):
    return int(meta["source_index"]), tuple(meta["image_shift"])


def _atom_rows(plan):
    rows = []
    for atom in _kind(plan, "atom"):
        meta = atom.metadata
        rows.append(
            (
                *_endpoint(meta),
                meta["site_id"],
                meta["label"],
                bool(meta["is_disordered"]),
                bool(meta["disorder_resolved"]),
                str(meta["disorder_group"]),
                float(meta["occupancy"]),
                float(atom.rgba[3]),
            )
        )
    return sorted(rows, key=repr)


def _bond_rows(plan):
    """One row per drawn half-bond: endpoint identities, signed shift, alpha."""
    atoms = {p.metadata["atom_index"]: p.metadata for p in _kind(plan, "atom")}
    rows = []
    for bond in _kind(plan, "bond"):
        first, second = (_endpoint(atoms[i]) for i in bond.metadata["atom_indices"])
        shift = tuple(int(value) for value in bond.metadata["right_image_shift"])
        if second < first:
            first, second = second, first
            shift = tuple(-value for value in shift)
        rows.append((first, second, shift, float(bond.rgba[3])))
    return sorted(rows)


def _assert_disorder_weights(plan, disorder):
    atoms = {p.metadata["atom_index"]: p for p in _kind(plan, "atom")}
    for atom in atoms.values():
        meta = atom.metadata
        weighted = meta["is_disordered"] and disorder != "none"
        expected = meta["occupancy"] if weighted else 1.0
        assert atom.rgba[3] == pytest.approx(expected)
    # Every partial site in these fixtures is loader-confirmed disorder and
    # every ordered site is fully occupied, so a stick takes the lighter end.
    for bond in _kind(plan, "bond"):
        ends = [atoms[i].rgba[3] for i in bond.metadata["atom_indices"]]
        assert bond.rgba[3] == pytest.approx(min(ends))
    assert any(atom.metadata["is_disordered"] for atom in atoms.values())


@pytest.mark.parametrize("mode,replicas", VIEWS)
@pytest.mark.parametrize("name", STRUCTURES)
def test_scene_adapter_and_loader_plan_the_same_bonds_and_disorder(
    entries, name, mode, replicas
):
    via_scene, via_loader = _plans(entries, name, mode, replicas)

    assert _atom_rows(via_scene) == _atom_rows(via_loader)
    assert _bond_rows(via_scene) == _bond_rows(via_loader)
    assert _bond_rows(via_loader)
    for plan in (via_scene, via_loader):
        _assert_disorder_weights(plan, "opacity")
        assert any(
            atom.metadata["is_disordered"] and atom.rgba[3] < 1.0
            for atom in _kind(plan, "atom")
        )
    assert [p.metadata for p in via_scene.primitives] == [
        p.metadata for p in via_loader.primitives
    ]
    np.testing.assert_array_equal(render_rgba(via_scene), render_rgba(via_loader))


@pytest.mark.parametrize("mode", ["cluster", "unit_cell"])
@pytest.mark.parametrize("name", STRUCTURES)
def test_disorder_none_is_opaque_on_both_entries(entries, name, mode):
    via_scene, via_loader = _plans(entries, name, mode, True, disorder="none")

    assert _atom_rows(via_scene) == _atom_rows(via_loader)
    assert _bond_rows(via_scene) == _bond_rows(via_loader)
    for plan in (via_scene, via_loader):
        _assert_disorder_weights(plan, "none")
        assert all(p.rgba[3] == 1.0 for p in _kind(plan, "atom") + _kind(plan, "bond"))


@pytest.mark.parametrize("mode", ["cluster", "unit_cell"])
def test_hidden_hydrogen_matches_on_a_prebuilt_scene(entries, mode):
    name = "synthetic_boundary_disorder.cif"
    via_scene, via_loader = _plans(entries, name, mode, True, show_hydrogen=False)

    assert _atom_rows(via_scene) == _atom_rows(via_loader)
    assert _bond_rows(via_scene) == _bond_rows(via_loader)
    for plan in (via_scene, via_loader):
        assert {p.metadata["element"] for p in _kind(plan, "atom")} == {"C", "O"}
        assert _kind(plan, "bond")


def test_scene_adapter_forwards_the_canonical_policies(monkeypatch):
    calls: dict[str, dict] = {}

    def fake_loaded_crystal(**kwargs):
        calls["load"] = kwargs
        return SimpleNamespace(scene={"show_hydrogen": False})

    def fake_bundle_scene(bundle, **kwargs):
        calls["scene"] = kwargs
        return {"title": "bundle title", "display_mode": kwargs["display_mode"]}

    monkeypatch.setattr(loader_api, "build_loaded_crystal", fake_loaded_crystal)
    monkeypatch.setattr(loader_api, "build_bundle_scene", fake_bundle_scene)

    thresholds = {("C", "O"): 1.6}
    scene = build_scene_from_cif(
        name="policy",
        title="requested title",
        cif_path="policy.cif",
        display_mode="unit_cell",
        include_boundary_replicas=False,
        include_cross_boundary_bond_endpoints=False,
        include_minor=False,
        bond_scale=1.1,
        bond_thresholds=thresholds,
    )

    assert scene == {"title": "requested title", "display_mode": "unit_cell"}
    assert calls["load"]["bond_scale"] == 1.1
    assert calls["load"]["bond_thresholds"] == thresholds
    assert calls["scene"]["display_mode"] == "unit_cell"
    assert calls["scene"]["include_boundary_replicas"] is False
    assert calls["scene"]["include_cross_boundary_bond_endpoints"] is False
    assert calls["scene"]["include_minor"] is False
    # Omitted hydrogen visibility still resolves through the loaded bundle.
    assert calls["scene"]["show_hydrogen"] is False

    build_scene_from_cif(name="policy", title="", cif_path="policy.cif")
    assert calls["load"]["bond_scale"] is None
    assert calls["load"]["bond_thresholds"] is None
    assert calls["scene"]["include_boundary_replicas"] is True
    assert calls["scene"]["include_cross_boundary_bond_endpoints"] is True
    assert calls["scene"]["include_minor"] is True
