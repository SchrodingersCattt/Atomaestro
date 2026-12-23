"""tert-Butyl over two orientations with no PART, judged by true membership."""

from __future__ import annotations

import numpy as np
import pytest

import mat_viewer.agent as agent

from ._cases import _rotation, jitter, judge, write_cif

pytestmark = pytest.mark.filterwarnings(
    "ignore:Structure contains disorder:UserWarning"
)

_CELL = 14.0
_TILT = np.radians(70.5)
_QUATERNARY = np.array([0.0, 0.0, 1.53])
_NOISE = [None, 0, 1, 2]


def _methyls(hydrogens):
    sites = []
    for azimuth in np.radians((0, 120, 240)):
        axis = np.array([
            np.sin(_TILT) * np.cos(azimuth), np.sin(_TILT) * np.sin(azimuth), np.cos(_TILT)
        ])
        carbon = _QUATERNARY + 1.53 * axis
        sites.append(("C", carbon))
        if not hydrogens:
            continue
        u = np.cross(axis, (0, 0, 1))
        u /= np.linalg.norm(u)
        v = np.cross(axis, u)
        for t in np.radians((30, 150, 270)):
            direction = axis * np.cos(_TILT) + np.sin(_TILT) * (u * np.cos(t) + v * np.sin(t))
            sites.append(("H", carbon + direction))
    return sites


def _turned(sites, angle):
    return [(element, _rotation(angle) @ position) for element, position in sites]


@pytest.mark.parametrize("seed", _NOISE)
@pytest.mark.parametrize("occupancies", [(0.5, 0.5), (0.6, 0.4)])
@pytest.mark.parametrize("hydrogens", [True, False], ids=["H", "noH"])
@pytest.mark.parametrize("angle", range(10, 111, 10))
def test_two_orientations(tmp_path, angle, hydrogens, occupancies, seed):
    random = None if seed is None else np.random.default_rng(seed)
    methyls = _methyls(hydrogens)
    rows, truth = [], []
    for copy, occupancy, sites in (
        (None, 1.0, [("O", np.zeros(3)), ("C", _QUATERNARY)]),
        (0, occupancies[0], methyls),
        (1, occupancies[1], _turned(methyls, angle)),
    ):
        for element, position in sites:
            moved = position if copy is None else jitter(position, random)
            frac = np.round(moved / _CELL + 0.4, 5)
            rows.append((f"{element}{len(rows)}", element, frac, occupancy, ".", "."))
            truth.append((frac, copy))
    structure = agent.load_structure(write_cif(tmp_path / "m.cif", rows))
    cross, drawn, flagged = judge(structure, truth)
    bonds = 1 + 2 * len(methyls)
    if seed is None:
        assert (cross, drawn) == (0, bonds)
    else:
        assert flagged or (cross == 0 and drawn == bonds), (cross, drawn)


@pytest.mark.parametrize("seed", _NOISE)
@pytest.mark.parametrize("angle", [20, 45, 80])
def test_one_orientation_listed_on_a_mirror(tmp_path, angle, seed):
    """O and the quaternary C sit on the mirror, which makes the other half."""
    random = None if seed is None else np.random.default_rng(seed)
    methyls = _turned(_methyls(True), angle)
    rows, truth = [], []
    for element, position, occupancy in (
        [("O", np.zeros(3), 1.0), ("C", _QUATERNARY, 1.0)]
        + [(e, jitter(p, random), 0.5) for e, p in methyls]
    ):
        frac = np.round(position / _CELL + (0.4, 0.5, 0.4), 5)
        rows.append((f"{element}{len(rows)}", element, frac, occupancy, ".", "."))
        truth.append((frac, None if occupancy == 1.0 else 0))
        if occupancy < 1.0:
            truth.append((frac * (1, -1, 1) % 1.0, 1))
    structure = agent.load_structure(write_cif(tmp_path / "m.cif", rows, mirror=True))
    cross, drawn, flagged = judge(structure, truth)
    bonds = 1 + 2 * len(methyls)
    assert flagged or (cross == 0 and drawn == bonds), (cross, drawn)
    if seed is None:
        assert (cross, drawn) == (0, bonds)


@pytest.mark.parametrize("seed", _NOISE)
def test_one_orientation_listed_on_an_inversion_centre(tmp_path, seed):
    """The whole O-tBu is disordered about an inversion centre."""
    random = None if seed is None else np.random.default_rng(seed)
    sites = [("O", np.zeros(3)), ("C", _QUATERNARY)] + _methyls(True)
    centre = np.array([0.5, 0.5, 0.5])
    offset = centre + (0.02, 0.015, -0.01) - _QUATERNARY / _CELL
    rows, truth = [], []
    for element, position in sites:
        frac = np.round(jitter(position, random) / _CELL + offset, 5)
        rows.append((f"{element}{len(rows)}", element, frac, 0.5, ".", "."))
        truth += [(frac, 0), ((2 * centre - frac) % 1.0, 1)]
    structure = agent.load_structure(write_cif(tmp_path / "m.cif", rows, inversion=True))
    cross, drawn, flagged = judge(structure, truth)
    bonds = 2 * (len(sites) - 1)
    assert flagged or (cross == 0 and drawn == bonds), (cross, drawn)
    if seed is None:
        assert (cross, drawn) == (0, bonds)
