from __future__ import annotations

from mat_viewer.structure.cif_parse import _normalise_cif_text, load_cif


def _charged_cif() -> str:
    return """data_ionic
_cell_length_a 5
_cell_length_b 5
_cell_length_c 5
_cell_angle_alpha 90
_cell_angle_beta 90
_cell_angle_gamma 90
_space_group_name_H-M_alt 'P 1'
_chemical_formula_moiety 'Fe3+ O2-'
loop_
_space_group_symop_operation_xyz
'x,y,z'
loop_
_atom_site_label
_atom_site_type_symbol
_atom_site_fract_x
_atom_site_fract_y
_atom_site_fract_z
_atom_site_occupancy
Fe1 Fe3+ 0 0 0 1
O1 O2- 0.2 0.2 0.2 1
"""


def test_cif_type_symbol_normalisation_does_not_rewrite_formula_metadata():
    text = _charged_cif()
    normalised = _normalise_cif_text(text)
    assert "_chemical_formula_moiety 'Fe3+ O2-'" in normalised
    assert "Fe1 Fe 0 0 0 1" in normalised
    assert "O1 O 0.2 0.2 0.2 1" in normalised


def test_load_cif_accepts_ionic_type_symbols(tmp_path):
    source = tmp_path / "ionic.cif"
    source.write_text(_charged_cif(), encoding="utf-8")

    parsed = load_cif(source)

    assert [atom["elem"] for atom in parsed.atoms] == ["Fe", "O"]
    assert [atom["label"] for atom in parsed.atoms] == ["Fe1", "O1"]


def test_cif_tied_images_preserve_signed_contacts_and_short_supercell_edges():
    from pathlib import Path

    import numpy as np
    from molcrys_kit.io.cif import read_mol_crystal
    from molcrys_kit.operations import create_supercell

    fixture = (
        Path(__file__).parents[1] / "fixtures" / "structures" / "synthetic_nacl.cif"
    )
    original = read_mol_crystal(str(fixture))
    parsed = load_cif(fixture).crystal
    assert parsed.get_bond_records() == original.get_bond_records()
    assert parsed.get_connectivity_report().max_rank == 3
    for before, after in zip(
        original.get_site_records(), parsed.get_site_records(), strict=True
    ):
        assert (after.site_id, after.occupancy) == (before.site_id, before.occupancy)
        assert after.image_shift == (0, 0, 0)
        entity = parsed.chemistry.components[after.molecule_index]
        assert entity.embedding.position(after.site_id) == after.cartesian_position_A
        np.testing.assert_allclose(
            after.fractional_position,
            np.subtract(before.fractional_position, before.image_shift),
            atol=1e-10,
        )

    # The simple graph copied by MolCrysKit used to carry 6.306 Å diagonals.
    copied = create_supercell(parsed, (4, 1, 1))
    lengths = [record.distance_A for record in copied.get_bond_records()]
    assert lengths
    np.testing.assert_allclose(lengths, 2.82)


def test_equal_distance_nonopposite_contacts_keep_the_reader_embedding():
    from pathlib import Path

    from molcrys_kit.io.cif import read_mol_crystal

    from mat_viewer.mck_compat.cif_images import prefer_tied_cif_home_images

    fixture = (
        Path(__file__).parents[1] / "fixtures" / "structures" / "synthetic_nacl.cif"
    )
    # Displace Cl1 transversely. The two equidistant contacts now point
    # along (±2.82, +0.282, 0), so their vectors are no longer opposites.
    source = fixture.read_text().replace(
        "Cl1       1.0  0.5  0.0", "Cl1       1.0  0.5  0.05"
    )
    crystal = read_mol_crystal(cif_text=source, attach_chemistry=False)
    before = crystal.get_site_records()
    contacts = [
        bond
        for bond in crystal.get_bond_records()
        if (bond.left_global_index, bond.right_global_index) == (0, 1)
    ]
    assert len(contacts) == 2
    assert all(bond.vector_A[1] > 0 for bond in contacts)
    prefer_tied_cif_home_images(crystal)
    assert crystal.get_site_records() == before
