"""Whole groups over two positions, written without any PART number.

Cases are judged by true membership: a bond between the two copies is wrong
even when the bond count comes out right.
"""

from __future__ import annotations

import numpy as np
import pytest
from ase.build import molecule

import mat_viewer.agent as agent
from mat_viewer.structure.inspect import disorder_notices

from ._cases import _rotation, jitter, judge, write_cif

pytestmark = pytest.mark.filterwarnings(
    "ignore:Structure contains disorder:UserWarning"
)

_CELL = 14.0
# name -> bonds of one molecule
_MOLECULES = {
    "C6H6": 12, "C5H5N": 11, "C4H4O": 9,
    "isobutane": 13, "bicyclobutane": 11, "CH3CONH2": 8,
}
_POSES = {
    "flip": (_rotation(180, (1, 0, 0)), (0.3, 0.2, 0.25)),
    "near": (_rotation(12), (0.15, 0.1, 0.1)),
    "far": (_rotation(50, (1, 1, 0)), (0.6, 0.5, 0.4)),
}
_TETRAHEDRON = np.array([[1, 1, 1], [1, -1, -1], [-1, 1, -1], [-1, -1, 1]]) / 3**0.5
_NOISE = [None, 0, 1, 2]
# Right at every noise level, or else flagged; these two are the ones where two
# sites of different elements nearly trade places.
_FLAGGED_EXACT = {("C5H5N", "flip", (0.5, 0.5))}


def _load(path, ordered, copies, occupancies, seed=None):
    """Load ordered ``(element, xyz)`` sites plus copies of the rest."""
    random = None if seed is None else np.random.default_rng(seed)
    rows, truth = [], []
    for copy, sites, occupancy in [(None, ordered, 1.0)] + [
        (k, sites, occupancy)
        for k, (sites, occupancy) in enumerate(zip(copies, occupancies))
    ]:
        for element, position in sites:
            frac = np.round(jitter(np.asarray(position, float), random) / _CELL + 0.4, 5)
            rows.append((f"{element}{len(rows)}", element, frac, occupancy, ".", "."))
            truth.append((frac, copy))
    return agent.load_structure(write_cif(path, rows)), truth


def _molecule(name, pose):
    source = molecule(name)
    positions = source.positions - source.positions.mean(0)
    matrix, shift = _POSES[pose]
    symbols = source.get_chemical_symbols()
    return [], [
        list(zip(symbols, positions)),
        list(zip(symbols, positions @ matrix.T + shift)),
    ]


def _check(path, ordered, copies, occupancies, seed, bonds):
    structure, truth = _load(path, ordered, copies, occupancies, seed)
    cross, drawn, flagged = judge(structure, truth)
    assert flagged or (cross == 0 and drawn == bonds), (cross, drawn)
    return cross, drawn, flagged


@pytest.mark.parametrize("seed", _NOISE)
@pytest.mark.parametrize("occupancies", [(0.6, 0.4), (0.5, 0.5)])
@pytest.mark.parametrize("pose", sorted(_POSES))
@pytest.mark.parametrize("name", sorted(_MOLECULES))
def test_each_copy_keeps_its_bonds(tmp_path, name, pose, occupancies, seed):
    ordered, copies = _molecule(name, pose)
    cross, drawn, flagged = _check(
        tmp_path / "m.cif", ordered, copies, occupancies, seed, 2 * _MOLECULES[name]
    )
    if seed is None and (name, pose, occupancies) not in _FLAGGED_EXACT:
        assert (cross, drawn) == (0, 2 * _MOLECULES[name])


@pytest.mark.parametrize("seed", _NOISE)
@pytest.mark.parametrize("angle", [20, 40, 60])
def test_perchlorate_without_part(tmp_path, angle, seed):
    turn = _rotation(angle, (1, 2, 3))
    oxygens = 1.43 * _TETRAHEDRON
    _check(
        tmp_path / "m.cif", [("Cl", (0, 0, 0))],
        [[("O", v) for v in oxygens], [("O", turn @ v) for v in oxygens]],
        (0.5, 0.5), seed, 8,
    )


@pytest.mark.parametrize("seed", _NOISE)
@pytest.mark.parametrize("angle", [30, 60])
@pytest.mark.parametrize(
    "element, radius, height, occupancies",
    [("F", 1.25, 1.95, (0.6, 0.4)), ("H", 1.03, 1.86, (0.5, 0.5))],
)
def test_methyl_without_part(tmp_path, element, radius, height, occupancies, angle, seed):
    def ring(r, z):
        return [
            np.array([r * np.cos(a), r * np.sin(a), z])
            for a in np.radians((0, 120, 240))
        ]

    ordered = [("C", (0, 0, 0)), ("C", (0, 0, 1.5))]
    ordered += [("H", site) for site in ring(1.03, -0.36)]
    sites = ring(radius, height)
    _check(
        tmp_path / "m.cif", ordered,
        [[(element, v) for v in sites], [(element, _rotation(angle) @ v) for v in sites]],
        occupancies, seed, 10,
    )


@pytest.mark.parametrize("seed", _NOISE)
def test_half_hydrogens_between_oxygens(tmp_path, seed):
    ordered = [("O", (2.75 * i, 0, 0)) for i in range(3)]
    copies = [[("H", (2.75 * i + d, 0, 0)) for i in range(2)] for d in (0.97, 1.78)]
    structure, truth = _load(tmp_path / "m.cif", ordered, copies, (0.5, 0.5), seed)
    _cross, drawn, flagged = judge(structure, truth)
    # Each proton is independent here: only its own O-H bond is real.
    assert drawn == 4 or flagged


def test_notice_says_how_far_the_grouping_can_be_trusted(tmp_path):
    def codes(structure):
        return [n["code"] for n in disorder_notices(structure.frames[0].bundle)]

    clean, _ = _load(tmp_path / "a.cif", *_molecule("C6H6", "flip"), (0.6, 0.4))
    assert codes(clean) == ["disorder_inferred"]
    # Equal halves of a flipped pyridine can trade the N for a C.
    mixed, _ = _load(tmp_path / "b.cif", *_molecule("C5H5N", "flip"), (0.5, 0.5))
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
