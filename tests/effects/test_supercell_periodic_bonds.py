"""Source periodic edges and their explicit display images survive a supercell."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from mat_viewer.effects.materialize import loaded_crystal_from_crystal
from mat_viewer.effects.operations import build_supercell
from mat_viewer.loader import build_bundle_scene
from mat_viewer.loader.structure_input import load_structure_input
from mat_viewer.render.radius import display_atom_radii
from mat_viewer.render.viewport_spec import resolve_viewport


NACL = Path(__file__).resolve().parents[1] / "fixtures" / "structures" / "synthetic_nacl.cif"


@pytest.mark.parametrize("shift", [0, 3])
def test_rocksalt_supercell_preserves_edges_and_frames_each_display(tmp_path, shift):
    # These equivalent site orders formerly yielded 32.256 and 29.0976 A.
    lines = NACL.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line.lstrip().startswith("Na  Na1"))
    rows = [line for line in lines[start:] if line.strip()]
    path = tmp_path / "nacl.cif"
    path.write_text("\n".join(lines[:start] + rows[shift:] + rows[:shift]) + "\n", encoding="utf-8")
    source = load_structure_input(path).frames[0].bundle.crystal
    outcome = build_supercell(source, {"a": 4, "b": 1, "c": 1})
    result = outcome.crystal
    before, after = source.get_bond_records(), result.get_bond_records()
    assert source.get_connectivity_report().max_rank == result.get_connectivity_report().max_rank == 3
    assert len(before) == 24 and len(after) == 96
    assert all(b.role == "coordination" and b.distance_A == pytest.approx(2.82) for b in after)
    sites = result.get_site_records()
    parents = source.get_site_records()
    for mapping in outcome.mappings:
        site = sites[mapping["output_global_index"]]
        parent = parents[mapping["source_global_index"]]
        assert (site.site_id, parent.site_id) == (mapping["output_site_id"], mapping["source_site_id"])
        np.testing.assert_allclose(
            site.cartesian_position_A,
            np.asarray(parent.cartesian_position_A) + np.asarray(mapping["image"]) @ source.lattice,
            atol=1e-8,
        )
    bundle = loaded_crystal_from_crystal(result, name="rocksalt")
    style = {
        "style": "ball_stick", "bond_radius": 0.15, "atom_scale": 1.0,
        "show_unit_cell": True, "camera": {"eye": {"x": 1, "y": 1, "z": 1}},
    }
    # Ball-and-stick radii follow the van der Waals rule: Na 0.20 x 2.27 and
    # Cl 0.20 x 1.75 Å (both were drawn at the 0.30 Å coordination floor).
    radius = {"Na": 0.454, "Cl": 0.35}
    for one_hop, count in [(False, 81), (True, 104), (False, 81)]:
        scene = build_bundle_scene(bundle, display_mode="unit_cell", one_hop_bond_context=one_hop)
        atoms = scene["draw_atoms"]
        drawn = display_atom_radii(atoms, style)
        np.testing.assert_allclose(drawn, [radius[atom["elem"]] for atom in atoms], atol=1e-8)
        coords = np.asarray([atom["cart"] for atom in atoms])
        assert len(coords) == count
        np.testing.assert_allclose(coords.min(axis=0), [-2.82] * 3 if one_hop else [0] * 3, atol=1e-8)
        np.testing.assert_allclose(coords.max(axis=0), [22.56, 5.64, 5.64], atol=1e-8)
        viewport = resolve_viewport(scene, style)
        low = (coords - drawn[:, None]).min(axis=0)
        high = (coords + drawn[:, None]).max(axis=0)
        # The 6 % pad on each side of the drawn spheres (12 % of the extent).
        assert viewport.x_range[1] - viewport.x_range[0] == pytest.approx((high[0] - low[0]) * 1.12)
        box = np.asarray(viewport.ranges)
        assert np.all(box[:, 0] < low + 1e-8)
        assert np.all(box[:, 1] > high - 1e-8)
        assert all(np.linalg.norm(b["end"] - b["start"]) == pytest.approx(2.82) for b in scene["bonds"])
    assert result.get_bond_records() == after

def test_supercell_keeps_arrays_and_constraints_local_to_each_component():
    from ase import Atoms
    from ase.constraints import FixAtoms
    from molcrys_kit.structures.crystal import MolecularCrystal
    from molcrys_kit.structures.molecule import CrystalMolecule

    lattice = np.diag([3.9, 6.0, 9.0])
    chain = CrystalMolecule(Atoms("Zn", positions=[[0, 0, 0]], cell=lattice, pbc=True), check_pbc=False)
    guest = CrystalMolecule(
        Atoms("CO", positions=[[1, 3, 5], [2.2, 3, 5]], cell=lattice, pbc=True), check_pbc=False,
    )
    chain.info.update(atom_indices=[0], bond_records=[
        {"left": 0, "right": 0, "vector": [3.9, 0, 0], "right_image_shift": [1, 0, 0], "role": "coordination"}
    ])
    guest.info.update(atom_indices=[1, 2], bond_records=[
        {"left": 1, "right": 2, "vector": [1.2, 0, 0], "right_image_shift": [0, 0, 0], "role": "covalent"}
    ])
    chain.set_initial_magnetic_moments([1.75])
    chain.set_constraint(FixAtoms(indices=[0]))
    guest.set_array("probe", np.asarray([3.25, 4.5]))
    guest.set_constraint(FixAtoms(indices=[1]))
    source = MolecularCrystal(lattice, [chain, guest])
    result = build_supercell(source, {"a": 2, "b": 1, "c": 1}).crystal

    assert sorted(c.rank for c in result.get_connectivity_report().components) == [0, 0, 1]
    for molecule in result.molecules:
        if molecule.get_chemical_symbols() == ["Zn", "Zn"]:
            assert "probe" not in molecule.arrays
            np.testing.assert_array_equal(molecule.get_initial_magnetic_moments(), [1.75, 1.75])
            fixed = sorted(i for constraint in molecule.constraints for i in constraint.get_indices())
            assert fixed == [0, 1]
        else:
            assert molecule.get_chemical_symbols() == ["C", "O"]
            assert "initial_magmoms" not in molecule.arrays
            np.testing.assert_array_equal(molecule.arrays["probe"], [3.25, 4.5])
            np.testing.assert_array_equal(molecule.constraints[0].get_indices(), [1])
