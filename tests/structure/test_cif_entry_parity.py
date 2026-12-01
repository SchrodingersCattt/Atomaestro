"""CIF upload, CLI ingestion and public scene APIs share one scientific source."""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path

import numpy as np
import pytest
from molcrys_kit.io import read_mol_crystal

from mat_viewer.agent import load_structure, prepare_render
from mat_viewer.loader import build_bundle_scene, load_uploaded_cif
from mat_viewer.render.cpu.raster import render_rgba
from mat_viewer.scene import build_scene_from_cif
from mat_viewer.transforms import apply_transforms, atoms_within_bonds

pytestmark = pytest.mark.filterwarnings("ignore:Structure contains disorder:UserWarning")

FIXTURE = Path(__file__).parents[1] / "fixtures" / "synthetic_boundary_disorder.cif"


@pytest.fixture(scope="module")
def inputs(tmp_path_factory):
    data = FIXTURE.read_bytes()
    upload = load_uploaded_cif(
        contents="data:text/plain;base64," + base64.b64encode(data).decode("ascii"),
        filename="renamed.cif",
        existing_names=[],
        upload_dir=str(tmp_path_factory.mktemp("upload")),
    )
    loaded = load_structure(FIXTURE)
    assert upload.source_sha256 == loaded.frames[0].bundle.source_sha256 == hashlib.sha256(data).hexdigest()
    return loaded, upload, read_mol_crystal(str(FIXTURE))


def _plans(inputs, mode, *, show_hydrogen=True, disorder=None, **groups):
    loaded, upload, crystal = inputs
    scene = build_scene_from_cif(
        name="compat", title="", cif_path=str(FIXTURE), display_mode=mode,
        show_hydrogen=show_hydrogen,
    )
    sources = [loaded, upload, scene]
    if mode != "cluster":
        sources.append(crystal)
    return [
        prepare_render(
            source, view={"display": mode},
            render_spec={
                "disorder": disorder, "show_hydrogen": show_hydrogen,
                "show_cell": False, "sphere_detail": (5, 8), "width": 96,
                "height": 80, "scale": 1, "background": (0, 0, 0, 0),
            },
            **groups,
        )
        for source in sources
    ]


def _atoms(plan):
    return [p for p in plan.primitives if p.metadata["kind"] == "atom"]


def _bonds(plan):
    return [p for p in plan.primitives if p.metadata["kind"] == "bond"]


@pytest.mark.parametrize("mode", ["cluster", "formula_unit", "unit_cell", "asymmetric_unit"])
def test_canonical_disorder_and_cross_boundary_bonds(inputs, mode):
    crystal = inputs[2]
    sites = {s.label: s for s in crystal.get_site_records()}
    reference_bonds = {
        (b.left_global_index, b.right_global_index): b.right_image_shift
        for b in crystal.get_bond_records()
    }
    plans = _plans(inputs, mode)
    for plan in plans:
        atoms = _atoms(plan)
        assert {atom.metadata["label"] for atom in atoms} == set(sites)
        for atom in atoms:
            site = sites[atom.metadata["label"]]
            assert atom.metadata["site_id"] == site.site_id
            assert atom.metadata["is_disordered"] == (site.disorder_group in {1, 2})
            assert atom.rgba[3] == pytest.approx(site.occupancy)
        seen = set()
        for bond in _bonds(plan):
            i, j = bond.metadata["atom_indices"]
            a, b = atoms[i], atoms[j]
            assert bond.metadata["site_ids"] == [a.metadata["site_id"], b.metadata["site_id"]]
            left, right = bond.metadata["source_atom_indices"]
            orientation = 1 if left < right else -1
            pair = tuple(sorted((left, right)))
            seen.add(pair)
            assert tuple(orientation * x for x in bond.metadata["right_image_shift"]) == reference_bonds[pair]
            assert bond.rgba[3] == pytest.approx(min(a.rgba[3], b.rgba[3]))
        assert seen == set(reference_bonds)
        assert any(shift == (-1, 0, 0) for shift in reference_bonds.values())
        assert [p.metadata for p in plan.primitives] == [p.metadata for p in plans[0].primitives]
    if mode == "formula_unit":
        reference = render_rgba(plans[0])
        assert np.any((reference[..., 3] > 0) & (reference[..., 3] < 255))
        for plan in plans[1:]:
            np.testing.assert_array_equal(render_rgba(plan), reference)


@pytest.mark.parametrize("disorder", ["opacity", "none"])
def test_hydrogen_and_selector_override_precedence(inputs, disorder):
    plans = _plans(
        inputs, "formula_unit", show_hydrogen=False, disorder=disorder,
        atom_groups=[{"id": "light-oxygen", "selector": {"elements": ["O"]}, "opacity": .8}],
        bond_groups=[{"id": "light-bonds", "selector": {"all": True}, "opacity": .4}],
    )
    for plan in plans:
        assert {a.metadata["element"] for a in _atoms(plan)} == {"C", "O"}
        assert all(a.rgba[3] == .8 for a in _atoms(plan) if a.metadata["element"] == "O")
        assert _bonds(plan) and all(b.rgba[3] == .4 for b in _bonds(plan))
    for plan in _plans(inputs, "formula_unit", disorder="none"):
        assert all(p.rgba[3] == 1 for p in _atoms(plan) + _bonds(plan))
        assert any(a.metadata["is_disordered"] for a in _atoms(plan))


def test_group_zero_lone_partial_site_is_opaque(tmp_path):
    path = tmp_path / "partial.cif"
    header = FIXTURE.read_text().split("C1 C")[0]
    path.write_text(header + "O1 O .4 .5 .5 .5 . 0\n", encoding="utf-8")
    scene = build_scene_from_cif(name="partial", title="", cif_path=str(path))
    for source in (load_structure(path), read_mol_crystal(str(path)), scene):
        atom, = _atoms(prepare_render(source))
        assert atom.metadata["occupancy"] == .5
        assert atom.metadata["is_disordered"] is False
        assert atom.rgba[3] == 1


def test_grow_and_repeat_use_the_recorded_cross_face_vectors(inputs):
    _, bundle, crystal = inputs
    scene = build_bundle_scene(bundle, display_mode="cluster")
    source_atoms = scene["_canonical_source_atoms"]
    carbon = next(atom for atom in scene["draw_atoms"] if atom["label"] == "C1")
    neighbours = atoms_within_bonds(
        [carbon], scene["M"], seed_indices=[0], hops=1,
        source_atoms=source_atoms,
        site_records=scene["_canonical_site_records"],
        bond_records=scene["_canonical_bond_records"],
    )
    records = crystal.get_bond_records()
    by_source = {atom["_source_index"]: atom for atom in neighbours}
    assert set(by_source) == {0, 1, 2, 3}
    for bond in records:
        assert bond.left_global_index == carbon["_source_index"]
        actual = by_source[bond.right_global_index]["cart"] - carbon["cart"]
        np.testing.assert_allclose(actual, bond.vector_A, atol=1e-10)

    repeated = apply_transforms(scene, [{"kind": "repeat", "params": {"a": 2}}])
    atoms = repeated["draw_atoms"]
    seen = set()
    for bond in repeated["bonds"]:
        i, j = bond["i"], bond["j"]
        left, right = atoms[i]["_source_index"], atoms[j]["_source_index"]
        pair = tuple(sorted((left, right)))
        ref = next(r for r in records if (r.left_global_index, r.right_global_index) == pair)
        sign = 1 if left < right else -1
        np.testing.assert_allclose(sign * (bond["end"] - bond["start"]), ref.vector_A, atol=1e-10)
        assert tuple(sign * x for x in bond["right_image_shift"]) == ref.right_image_shift
        seen.add(pair)
    assert seen == {(r.left_global_index, r.right_global_index) for r in records}
