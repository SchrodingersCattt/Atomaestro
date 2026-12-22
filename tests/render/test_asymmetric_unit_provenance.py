"""The asymmetric unit is chosen by symmetry provenance, never by label."""

from __future__ import annotations

import pytest

import mat_viewer.agent as agent
from mat_viewer.scene import build_scene_from_cif

_TWO_NA1 = """data_two_na
_cell_length_a 6
_cell_length_b 6
_cell_length_c 6
_cell_angle_alpha 90
_cell_angle_beta 90
_cell_angle_gamma 90
_space_group_name_H-M_alt 'P 1'
loop_
_space_group_symop_operation_xyz
'x,y,z'
loop_
_atom_site_label
_atom_site_type_symbol
_atom_site_fract_x
_atom_site_fract_y
_atom_site_fract_z
Na1 Na 0.25 0.25 0.25
Na1 Na 0.75 0.75 0.75
"""


@pytest.mark.parametrize("mode", ["asymmetric_unit", "unit_cell"])
def test_two_sites_sharing_a_label_are_both_drawn(tmp_path, mode):
    path = tmp_path / "two_na.cif"
    path.write_text(_TWO_NA1, encoding="utf-8")
    plan = agent.prepare_render(agent.load_structure(path), view={"display": mode})
    assert sum(p.metadata["kind"] == "atom" for p in plan.primitives) == 2
    scene = build_scene_from_cif(
        name="two", title="", cif_path=str(path), display_mode=mode
    )
    assert len(scene["draw_atoms"]) == 2


def test_provenance_that_mixes_elements_hides_no_atom():
    # Imported here: ``display_modes`` cannot be the first mat_viewer import.
    from mat_viewer.render.display_modes import _asymmetric_unit_atoms

    atoms = [
        {"elem": "C", "_asym_index": 0, "_source_index": 0},
        {"elem": "H", "_asym_index": 0, "_source_index": 1},
        {"elem": "H", "_asym_index": 0, "_source_index": 2},
    ]
    assert len(_asymmetric_unit_atoms(atoms)) == 3
