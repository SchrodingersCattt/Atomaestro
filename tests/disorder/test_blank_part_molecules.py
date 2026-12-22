"""Whole molecules over two positions, written without any PART number."""

from __future__ import annotations

import numpy as np
import pytest
from ase.build import molecule

import mat_viewer.agent as agent
from mat_viewer.structure.inspect import disorder_notices

from ._cases import write_cif

pytestmark = pytest.mark.filterwarnings(
    "ignore:Structure contains disorder:UserWarning"
)

# name -> bonds of one molecule
_MOLECULES = {
    "C6H6": 12, "C5H5N": 11, "C4H4O": 9,
    "isobutane": 13, "bicyclobutane": 11, "CH3CONH2": 8,
}


def _rotation(axis, degrees):
    x, y, z = np.asarray(axis, float) / np.linalg.norm(axis)
    cross = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
    t = np.radians(degrees)
    return np.eye(3) + np.sin(t) * cross + (1 - np.cos(t)) * cross @ cross


_POSES = {
    "flip": (_rotation((1, 0, 0), 180), (0.3, 0.2, 0.25)),
    "near": (_rotation((0, 0, 1), 12), (0.15, 0.1, 0.1)),
    "far": (_rotation((1, 1, 0), 50), (0.6, 0.5, 0.4)),
}


def _load(path, name, pose, occupancies):
    source = molecule(name)
    positions = source.positions - source.positions.mean(0)
    matrix, shift = _POSES[pose]
    rows = []
    for k, (moved, occupancy) in enumerate(
        zip((positions, positions @ matrix.T + shift), occupancies)
    ):
        for i, (element, position) in enumerate(
            zip(source.get_chemical_symbols(), moved)
        ):
            rows.append((
                f"{element}{i}_{k}", element, position / 14.0 + 0.4,
                occupancy, ".", ".",
            ))
    return agent.load_structure(write_cif(path, rows))


@pytest.mark.parametrize("occupancies", [(0.6, 0.4), (0.5, 0.5)])
@pytest.mark.parametrize("pose", sorted(_POSES))
@pytest.mark.parametrize("name", sorted(_MOLECULES))
def test_each_copy_keeps_its_bonds(tmp_path, name, pose, occupancies):
    structure = _load(tmp_path / "m.cif", name, pose, occupancies)
    plan = agent.prepare_render(
        structure, view={"display": "unit_cell"},
        render_spec={"fade_periodic_bonds": False},
    )
    drawn = [p.metadata for p in plan.primitives if p.metadata["kind"] == "atom"]
    pairs = {
        tuple(sorted(p.metadata["atom_indices"]))
        for p in plan.primitives if p.metadata["kind"] == "bond"
    }
    assert len(pairs) == 2 * _MOLECULES[name]
    assert len({i for pair in pairs for i in pair}) == len(drawn)


def test_notice_says_how_far_the_grouping_can_be_trusted(tmp_path):
    def codes(structure):
        return [n["code"] for n in disorder_notices(structure.frames[0].bundle)]

    clean = _load(tmp_path / "a.cif", "C6H6", "flip", (0.6, 0.4))
    assert codes(clean) == ["disorder_inferred"]
    # Equal halves of a flipped pyridine can trade the N for a C.
    mixed = _load(tmp_path / "b.cif", "C5H5N", "flip", (0.5, 0.5))
    assert codes(mixed) == ["disorder_inferred_ambiguous"]
    assert "PART" in disorder_notices(mixed.frames[0].bundle)[0]["message"]


def test_no_notice_for_part_numbers_or_a_shared_position(tmp_path):
    from ._cases import CASES

    rows, inversion, _molecules = CASES["assembly_part12"]
    tagged = agent.load_structure(
        write_cif(tmp_path / "tagged.cif", rows, inversion=inversion)
    )
    alloy = agent.load_structure(write_cif(tmp_path / "alloy.cif", [
        (f"{element}1", element, (0.0, 0.0, 0.0), 0.5, ".", ".")
        for element in ("Fe", "Ni")
    ]))
    for structure in (tagged, alloy):
        assert disorder_notices(structure.frames[0].bundle) == []
