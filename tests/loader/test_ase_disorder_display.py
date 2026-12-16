"""Use the explicit ASE PART labels in display styles, without selecting a conformer."""

import numpy as np
import pytest
from ase import Atoms

from mat_viewer.loader import build_bundle_scene
from mat_viewer.loader.structure_input import build_loaded_crystal_from_ase


@pytest.mark.parametrize("assembly", [True, False])
def test_ase_part_opacity_keeps_complete_alternatives(tmp_path, assembly):
    atoms = Atoms(
        "NCCCC",
        positions=[[5, 5, 5], [6.4, 5, 5], [7.8, 5, 5], [6.2, 5.8, 5], [7.6, 5.8, 5]],
        cell=[12, 12, 12],
        pbc=True,
    )
    atoms.set_array("occupancy", np.array([1.0, 0.5, 0.5, 0.5, 0.5]))
    atoms.set_array("disorder_group", np.array([0, 1, 1, 2, 2]))
    if assembly:
        atoms.set_array("assembly", np.array([".", "A", "A", "A", "A"]))
    bundle = build_loaded_crystal_from_ase(
        atoms, path=tmp_path / "parts.extxyz", frame_index=0, input_format="extxyz"
    )
    view = build_bundle_scene(bundle, display_mode="unit_cell", include_minor=True)
    sites = view["draw_atoms"]
    assert len(sites) == 5
    for site in sites:
        assert site["disorder_alpha"] == site["occ"]
        assert site["is_disordered"] == (site["occ"] < 1)
        assert not site["disorder_resolved"]
    assert view["bonds"]
    for bond in view["bonds"]:
        left, right = sites[bond["i"]], sites[bond["j"]]
        assert bond["is_disordered"]
        assert bond["alpha_i"] == left["occ"]
        assert bond["alpha_j"] == right["occ"]
        if assembly:
            assert left["dg"] == right["dg"] or "0" in (left["dg"], right["dg"])


def test_ase_single_group_zero_partial_site_stays_ordered(tmp_path):
    atoms = Atoms("C", positions=[[5, 5, 5]], cell=[12, 12, 12], pbc=True)
    atoms.set_array("occupancy", np.array([0.5]))
    atoms.set_array("disorder_group", np.array([0]))
    bundle = build_loaded_crystal_from_ase(
        atoms, path=tmp_path / "partial.extxyz", frame_index=0, input_format="extxyz"
    )
    view = build_bundle_scene(bundle, display_mode="unit_cell", include_minor=True)
    assert not view["draw_atoms"][0]["is_disordered"]
    assert view["draw_atoms"][0]["disorder_alpha"] == 1.0
