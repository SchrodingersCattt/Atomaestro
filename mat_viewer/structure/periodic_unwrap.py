"""Deterministic molecule images derived from public MCK bond records.

This module is a pure helper below both the loader and scene assembly. It
reads only the signed ``BondRecord`` shifts and the molecule membership that
MolCrysKit already published, so it re-perceives nothing and applies no
geometric criterion.
"""

from __future__ import annotations

from typing import Any

import numpy as np


def molecule_members(analysis: Any) -> list[list[int]]:
    """Global site indices of every molecule, indexed by molecule index.

    A ``CrystalAnalysis`` carries them as ``mol_indices``. Any other object
    that meets the public structure contract carries the same grouping in
    its SiteRecords (``molecule_index`` and ``global_index``).
    """
    members = getattr(analysis, "mol_indices", None)
    if members is not None:
        return [[int(index) for index in group] for group in members]
    grouped: dict[int, list[int]] = {}
    for record in analysis.site_records:
        grouped.setdefault(int(record.molecule_index), []).append(
            int(record.global_index)
        )
    size = max(grouped, default=-1) + 1
    return [sorted(grouped.get(index, [])) for index in range(size)]


def unwrap_from_bond_records(
    atoms: list[dict[str, Any]],
    matrix: Any,
    analysis: Any,
) -> list[dict[str, Any]]:
    """Return continuous finite molecules without trusting traversal images.

    MolCrysKit's signed ``BondRecord.right_image_shift`` is the invariant:
    ``left@q`` is connected to ``right@(q + shift)``.  Reconstructing integer
    image potentials from those records makes the selected molecule image
    independent of ASE/NumPy neighbour traversal order.

    Records that give every site one consistent integer image describe a
    finite molecule (translation rank 0), however many lattice periods its
    continuous coordinates cover, so it is unwrapped. Records that close a
    cycle with a nonzero lattice translation (rank above 0) describe a
    periodic network and keep their stored images. The extent of the
    coordinates never decides between the two: it measures how long a finite
    molecule is, not whether it repeats.
    """
    out = [dict(atom) for atom in atoms]
    for index, atom in enumerate(out):
        atom["_unwrapped"] = False
        atom["_source_index"] = index

    matrix_array = np.asarray(matrix, dtype=float)
    records = list(analysis.bond_records)
    for molecule_index, members in enumerate(molecule_members(analysis)):
        member_set = {int(value) for value in members}
        adjacency: dict[int, list[tuple[int, tuple[int, int, int]]]] = {
            index: [] for index in member_set
        }
        for record in records:
            left = int(record["left"])
            right = int(record["right"])
            if left not in member_set or right not in member_set:
                continue
            shift = tuple(int(value) for value in record["right_image_shift"])
            adjacency[left].append((right, shift))
            adjacency[right].append((left, tuple(-value for value in shift)))
        for neighbours in adjacency.values():
            neighbours.sort(key=lambda item: (item[0], item[1]))

        potentials: dict[int, tuple[int, int, int]] = {}
        inconsistent = False
        for anchor in sorted(member_set):
            if anchor in potentials:
                continue
            potentials[anchor] = (0, 0, 0)
            queue = [anchor]
            while queue:
                current = queue.pop(0)
                current_shift = potentials[current]
                for neighbour, edge_shift in adjacency[current]:
                    proposed = tuple(
                        current_shift[axis] + edge_shift[axis]
                        for axis in range(3)
                    )
                    known = potentials.get(neighbour)
                    if known is None:
                        potentials[neighbour] = proposed
                        queue.append(neighbour)
                    elif known != proposed:
                        inconsistent = True

        continuous_frac: dict[int, np.ndarray] = {}
        for index in sorted(member_set):
            if not 0 <= index < len(out):
                continue
            wrapped = np.asarray(out[index].get("frac"), dtype=float)
            if wrapped.shape != (3,) or not np.all(np.isfinite(wrapped)):
                continue
            continuous_frac[index] = wrapped + np.asarray(
                potentials.get(index, (0, 0, 0)), dtype=float
            )

        # A non-zero cycle translation is a periodic network, not a finite
        # molecule image. Only that cycle test separates the two; a long
        # finite molecule is unwrapped like a short one.
        if inconsistent:
            continue

        for index, frac in continuous_frac.items():
            out[index]["_wrapped_frac"] = np.asarray(
                out[index].get("frac"), dtype=float
            ).copy()
            out[index]["_source_molecule_index"] = molecule_index
            out[index]["frac"] = frac
            out[index]["cart"] = frac @ matrix_array
            out[index]["_unwrapped"] = True
    return out


__all__ = ["molecule_members", "unwrap_from_bond_records"]
