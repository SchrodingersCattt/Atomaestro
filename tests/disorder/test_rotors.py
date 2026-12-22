"""Rotational disorder: every orientation is one alternative, at any angle."""

from __future__ import annotations

import time

import numpy as np
import pytest

from mat_viewer import disorder

_CELL = 16.0
_TETRAHEDRON = np.array([[1, 1, 1], [1, -1, -1], [-1, 1, -1], [-1, -1, 1]]) / 3**0.5
_OCTAHEDRON = np.array(
    [[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]], float
)
_AXES = {"3fold": (1, 1, 1), "general": (1, 2, 3)}
_THIRD = 0.3333


def _rotation(axis, degrees):
    x, y, z = np.asarray(axis, float) / np.linalg.norm(axis)
    cross = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
    t = np.radians(degrees)
    return np.eye(3) + np.sin(t) * cross + (1 - np.cos(t)) * cross @ cross


def _atom(element, position, occupancy=1.0, orientation=None):
    position = np.asarray(position, float)
    return {
        "elem": element, "label": element, "occ": occupancy,
        "cart": position + 0.4 * _CELL, "frac": position / _CELL + 0.4,
        "dg": ".", "da": ".", "orientation": orientation,
    }


def _shell(centre, ligand, sites, rotations, occupancies):
    atoms = [_atom(centre, (0, 0, 0))]
    for k, (matrix, occupancy) in enumerate(zip(rotations, occupancies)):
        atoms += [_atom(ligand, matrix @ site, occupancy, k) for site in sites]
    return atoms


def _ring(radius, height):
    return [
        np.array([radius * np.cos(a), radius * np.sin(a), height])
        for a in np.radians((0, 120, 240))
    ]


def _rotor(element, radius, height, angles, occupancies):
    """A three-fold group (CF3, CH3) on an ordered C-C."""
    far = np.array([0, 0, 1.5])
    atoms = [_atom("C", (0, 0, 0)), _atom("C", far)]
    atoms += [_atom("H", site) for site in _ring(1.03, -0.36)]
    for k, (angle, occupancy) in enumerate(zip(angles, occupancies)):
        turn = _rotation((0, 0, 1), angle)
        atoms += [
            _atom(element, turn @ (site - far) + far, occupancy, k)
            for site in _ring(radius, height)
        ]
    return atoms


def _noisy(atoms, seed):
    """A copy with every site moved by 0.03 angstrom per axis."""
    random = np.random.default_rng(seed)
    moved = []
    for atom in atoms:
        step = random.normal(0.0, 0.03, 3)
        moved.append(dict(atom, cart=atom["cart"] + step, frac=atom["frac"] + step / _CELL))
    return moved


def _assert_orientations(atoms, count):
    """Pure orientations as written; with noise, pure or flagged."""
    for seed in (0, 1, 2):
        noisy = _noisy(atoms, seed)
        disorder.resolve(noisy, np.eye(3) * _CELL)
        if disorder.inference_state(noisy) != "ambiguous":
            _assert_pure(noisy, count)
    disorder.resolve(atoms, np.eye(3) * _CELL)
    _assert_pure(atoms, count)


def _assert_pure(atoms, count):
    split = [a for a in atoms if a["orientation"] is not None]
    records = [disorder.record(a) for a in split]
    assert all(r.alternative is not None for r in records)
    assert len({r.assembly for r in records}) == 1
    groups: dict = {}
    for atom, record in zip(split, records):
        groups.setdefault(record.alternative, set()).add(atom["orientation"])
    assert len(groups) == count
    assert all(len(found) == 1 for found in groups.values())


_OCCUPANCIES = [(0.5, 0.5), (0.6, 0.4)]


@pytest.mark.parametrize("occupancies", _OCCUPANCIES)
@pytest.mark.parametrize("axis", sorted(_AXES))
@pytest.mark.parametrize("angle", range(10, 91, 10))
def test_perchlorate(angle, axis, occupancies):
    turns = (np.eye(3), _rotation(_AXES[axis], angle))
    _assert_orientations(
        _shell("Cl", "O", 1.43 * _TETRAHEDRON, turns, occupancies), 2
    )


@pytest.mark.parametrize("occupancies", _OCCUPANCIES)
@pytest.mark.parametrize("group", [("F", 1.25, 1.95), ("H", 1.03, 1.86)], ids=["CF3", "CH3"])
@pytest.mark.parametrize("angle", range(10, 111, 10))
def test_three_fold_group(angle, group, occupancies):
    _assert_orientations(_rotor(*group, (0, angle), occupancies), 2)


@pytest.mark.parametrize("occupancies", _OCCUPANCIES)
@pytest.mark.parametrize("axis", sorted(_AXES))
@pytest.mark.parametrize("angle", [20, 30, 45, 60])
def test_hexafluorophosphate(angle, axis, occupancies):
    turns = (np.eye(3), _rotation(_AXES[axis], angle))
    _assert_orientations(_shell("P", "F", 1.6 * _OCTAHEDRON, turns, occupancies), 2)


def test_centre_on_a_symmetry_element():
    turns = (np.eye(3), -np.eye(3))
    _assert_orientations(
        _shell("S", "O", 1.47 * _TETRAHEDRON, turns, (0.5, 0.5)), 2
    )


@pytest.mark.parametrize("angle", [20, 30, 40])
def test_three_way_rotors(angle):
    turns = (np.eye(3), _rotation((1, 2, 3), angle), _rotation((3, -1, 2), 2 * angle))
    _assert_orientations(
        _shell("Cl", "O", 1.43 * _TETRAHEDRON, turns, (_THIRD,) * 3), 3
    )
    _assert_orientations(
        _rotor("F", 1.25, 1.95, (0, angle, 2 * angle), (_THIRD,) * 3), 3
    )


@pytest.mark.parametrize("angles", [None, (0, 40), (0, 90)])
def test_three_membered_ring_on_an_ordered_atom_stays_together(angles):
    """CH2-CH2 of a cyclopropane: 60 degrees at the ordered carbon is real."""
    from ase.build import molecule

    ring = molecule("C3H6_D3h")
    symbols, positions = ring.get_chemical_symbols(), ring.positions
    carbons = [i for i, element in enumerate(symbols) if element == "C"]
    apex = carbons[0]
    ordered = [apex] + [
        i for i, element in enumerate(symbols)
        if element == "H" and np.linalg.norm(positions[i] - positions[apex]) < 1.2
    ]
    moving = [i for i in range(len(symbols)) if i not in ordered]
    axis = positions[carbons[1:]].mean(0) - positions[apex]
    atoms = [_atom(symbols[i], positions[i] - positions[apex]) for i in ordered]
    for k, angle in enumerate(angles or (0,)):
        turn = _rotation(axis, angle)
        atoms += [
            _atom(symbols[i], turn @ (positions[i] - positions[apex]), 0.5, k)
            for i in moving
        ]
    if angles is None:
        disorder.resolve(atoms, np.eye(3) * _CELL)
        assert all(disorder.record(a).alternative is None for a in atoms)
    else:
        _assert_orientations(atoms, 2)


@pytest.mark.parametrize(
    "sites, occupancy, box", [(20, 0.5, 1.5), (64, 0.17, 2.5), (400, 0.5, 7.0)]
)
def test_unsolvable_input_ends_in_bounded_time(sites, occupancy, box):
    """Random sites on top of each other admit no sensible partition."""
    random = np.random.default_rng(0)
    atoms = [
        _atom("C", random.random(3) * box, occupancy) for _ in range(sites)
    ]
    started = time.perf_counter()
    disorder.resolve(atoms, np.eye(3) * _CELL)
    assert time.perf_counter() - started < 30
    assert disorder.inference_state(atoms) == "ambiguous"
