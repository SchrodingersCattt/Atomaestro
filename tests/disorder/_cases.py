"""Ethanol CIFs covering the ways a disordered structure can be written.

Every molecule in every case is a whole ethanol, so "bonded within an
alternative, never across" has one observable form: each connected component
of the drawn bond graph is one C2H6O with a single occupancy.
"""

from __future__ import annotations

import collections
from pathlib import Path

import numpy as np
from ase.build import molecule

import mat_viewer.agent as agent
from mat_viewer.structure.inspect import disorder_notices

_CELL = 14.0
_ETHANOL = molecule("CH3CH2OH")
_SYMBOLS = _ETHANOL.get_chemical_symbols()
_BASE = _ETHANOL.positions - _ETHANOL.positions.mean(0)


def _rotation(degrees, axis=(0.0, 0.0, 1.0)):
    x, y, z = np.asarray(axis, dtype=float) / np.linalg.norm(axis)
    c, s = np.cos(np.radians(degrees)), np.sin(np.radians(degrees))
    cross = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
    return c * np.eye(3) + s * cross + (1 - c) * np.outer((x, y, z), (x, y, z))


_SECOND = _BASE @ _rotation(70).T + (0.25, 0.15, 0.2)
_THIRD = _BASE @ _rotation(145).T + (-0.2, 0.25, -0.25)


def write_cif(
    path: Path, rows, *, inversion: bool = False, mirror: bool = False
) -> Path:
    """``rows`` are ``(label, element, frac, occupancy, assembly, group)``."""
    ops = ["x,y,z"] + (["-x,-y,-z"] if inversion else [])
    ops += ["x,-y,z"] if mirror else []
    group_name = "P -1" if inversion else "P m" if mirror else "P 1"
    head = [
        "data_disorder",
        *(f"_cell_length_{axis} {_CELL}" for axis in "abc"),
        *(f"_cell_angle_{axis} 90" for axis in ("alpha", "beta", "gamma")),
        f"_space_group_name_H-M_alt '{group_name}'",
        "loop_",
        "_space_group_symop_operation_xyz",
        *(f"'{op}'" for op in ops),
        "loop_",
        *(
            f"_atom_site_{name}"
            for name in (
                "label", "type_symbol", "fract_x", "fract_y", "fract_z",
                "occupancy", "disorder_assembly", "disorder_group", "U_iso_or_equiv",
            )
        ),
    ]
    body = [
        f"{label} {element} {f[0]:.5f} {f[1]:.5f} {f[2]:.5f} {occ} {assembly} {group} 0.03"
        for label, element, f, occ, assembly, group in rows
    ]
    path.write_text("\n".join(head + body) + "\n", encoding="utf-8")
    return path


def _ethanols(center, occupancies, groups, assembly=".", suffixes=("A", "B", "C")):
    rows = []
    for k, (positions, occupancy, group) in enumerate(
        zip((_BASE, _SECOND, _THIRD), occupancies, groups)
    ):
        seen: collections.Counter = collections.Counter()
        for element, position in zip(_SYMBOLS, positions):
            seen[element] += 1
            rows.append((
                f"{element}{seen[element]}{suffixes[k]}", element,
                position / _CELL + center, occupancy, assembly, group,
            ))
    return rows


_GENERAL = np.array([0.4, 0.4, 0.4])
_ON_INVERSION = np.array([0.51, 0.49, 0.505])
_NEAR_INVERSION = np.array([0.45, 0.45, 0.45])
_ON_FACE = np.array([0.0, 0.4, 0.4])

# name -> (rows, has inversion, whole molecules in the unit cell)
CASES = {
    "assembly_part12": (_ethanols(_GENERAL, (.65, .35), (1, 2), "A"), False, 2),
    "part12_no_assembly": (_ethanols(_GENERAL, (.65, .35), (1, 2)), False, 2),
    "blank_part_unequal": (_ethanols(_GENERAL, (.65, .35), (".", ".")), False, 2),
    "blank_part_half": (_ethanols(_GENERAL, (.5, .5), (".", ".")), False, 2),
    "negative_part_on_inversion": (_ethanols(_ON_INVERSION, (.5,), (-1,)), True, 2),
    "blank_part_on_inversion": (_ethanols(_ON_INVERSION, (.5,), (".",)), True, 2),
    "two_negative_parts_on_inversion": (
        _ethanols(_ON_INVERSION, (.3, .2), (-1, -2)), True, 4,
    ),
    "part12_same_labels": (
        _ethanols(_GENERAL, (.65, .35), (1, 2), "A", suffixes=("", "")), False, 2,
    ),
    "part12_near_inversion": (
        _ethanols(_NEAR_INVERSION, (.65, .35), (1, 2), "A"), True, 4,
    ),
    "three_parts": (_ethanols(_GENERAL, (.5, .3, .2), (1, 2, 3), "A"), False, 3),
    "three_blank_parts": (
        _ethanols(_GENERAL, (.5, .3, .2), (".", ".", ".")), False, 3,
    ),
    "across_cell_face": (_ethanols(_ON_FACE, (.65, .35), (1, 2), "A"), False, 2),
    "across_cell_face_blank": (
        _ethanols(_ON_FACE, (.65, .35), (".", ".")), False, 2,
    ),
}


def hydroxyl_rows(groups=(1, 2), occupancies=(.6, .4)):
    """An ordered ethyl group carrying a hydroxyl split over two positions."""
    center = _GENERAL
    oxygen = _SYMBOLS.index("O")
    hydrogen = next(
        i for i, element in enumerate(_SYMBOLS)
        if element == "H" and np.linalg.norm(_BASE[i] - _BASE[oxygen]) < 1.1
    )
    carbons = [i for i, element in enumerate(_SYMBOLS) if element == "C"]
    alpha = min(carbons, key=lambda i: np.linalg.norm(_BASE[i] - _BASE[oxygen]))
    beta = next(i for i in carbons if i != alpha)
    turn = _rotation(50, _BASE[alpha] - _BASE[beta])
    rows = []
    for i, (element, position) in enumerate(zip(_SYMBOLS, _BASE)):
        if i not in (oxygen, hydrogen):
            rows.append((f"{element}{i}", element, position / _CELL + center, 1, ".", "."))
            continue
        moved = turn @ (position - _BASE[alpha]) + _BASE[alpha]
        for suffix, where, occupancy, group in zip(
            "AB", (position, moved), occupancies, groups
        ):
            rows.append((
                f"{element}{i}{suffix}", element, where / _CELL + center,
                occupancy, ".", group,
            ))
    return rows


def judge(structure, truth) -> tuple[int, int, bool]:
    """Judge drawn bonds by which true copy each end belongs to.

    ``truth`` lists ``(frac, copy)`` for every site, images included, with
    ``copy`` ``None`` for ordered atoms. Returns the bonds joining two
    different copies, all bonds drawn, and whether a grouping was flagged.
    """
    atoms = structure.frames[0].bundle.raw_atoms
    points = np.array([frac for frac, _copy in truth])
    copy_of = []
    for atom in atoms:
        offset = points - np.asarray(atom["frac"])
        offset -= np.round(offset)
        nearest = int(np.argmin(np.abs(offset).max(axis=1)))
        assert np.abs(offset[nearest]).max() < 2e-4
        copy_of.append(truth[nearest][1])
    plan = agent.prepare_render(
        structure, view={"display": "unit_cell"},
        render_spec={"fade_periodic_bonds": False},
    )
    source = {
        p.metadata["atom_index"]: p.metadata.get("source_index", p.metadata["atom_index"])
        for p in plan.primitives if p.metadata["kind"] == "atom"
    }
    pairs = {
        tuple(sorted(p.metadata["atom_indices"]))
        for p in plan.primitives if p.metadata["kind"] == "bond"
    }
    cross = 0
    for i, j in pairs:
        ends = {copy_of[source[i]], copy_of[source[j]]} - {None}
        cross += len(ends) > 1
    codes = [n["code"] for n in disorder_notices(structure.frames[0].bundle)]
    return cross, len(pairs), "disorder_inferred_ambiguous" in codes


def jitter(position, random):
    """``position`` in angstrom, moved by 0.03 per axis unless noise is off."""
    return position if random is None else position + random.normal(0.0, 0.03, 3)
