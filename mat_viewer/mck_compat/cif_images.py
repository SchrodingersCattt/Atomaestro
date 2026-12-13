"""Choose a stable CIF embedding when opposite periodic contacts tie."""

from __future__ import annotations

from collections import defaultdict

import numpy as np
from molcrys_kit.constants.config import (
    KEY_FRAC_X,
    KEY_FRAC_Y,
    KEY_FRAC_Z,
    KEY_IMAGE_SHIFT,
)

from ..structure.connectivity import BOND_IMAGE_RESIDUAL
from .registry import MolCrysKitCompatibilityError, require_supported_molcryskit


def prefer_tied_cif_home_images(crystal) -> None:
    """Normalize only a fresh CIF read, before site projection or registration.

    MolCrysKit 0.9 takes the first ASE neighbour per pair for its simple
    graph. Opposite half-cell contacts can then put different sites on
    different sides of the origin. Its supercell builder copies this
    embedding but drops the parallel records. Prefer the original CIF
    images only if every graph edge already has that contact and all
    alternatives are its exact opposite. Keep all signed records intact.
    """
    try:
        require_supported_molcryskit()
    except MolCrysKitCompatibilityError:
        # The loader reports an unsupported release as a resolution failure.
        return
    # The 0.9 CIF reader stores the parallel records on each molecule.
    # Avoid rebuilding all public records for ordinary molecular inputs.
    if not any(
        len(mol.info.get("bond_records") or ()) > mol.graph.number_of_edges()
        for mol in crystal.molecules
    ):
        return
    by_molecule = defaultdict(list)
    for record in crystal.get_bond_records():
        by_molecule[record.molecule_index].append(record)

    for index, records in by_molecule.items():
        molecule = crystal.molecules[index]
        if len(records) <= molecule.graph.number_of_edges():
            continue
        if not molecule.info.get("unwrap_completed", True):
            continue
        keys = (KEY_FRAC_X, KEY_FRAC_Y, KEY_FRAC_Z)
        if not all(key in molecule.arrays for key in keys):
            continue
        fractional = np.column_stack([molecule.arrays[key] for key in keys])
        matrix = np.asarray(crystal.lattice, dtype=float)
        delta = molecule.positions @ np.linalg.inv(matrix) - fractional
        shift = np.rint(delta)
        if not np.allclose(delta, shift, rtol=0, atol=BOND_IMAGE_RESIDUAL):
            continue
        if np.any(shift[:, ~np.asarray(crystal.pbc, dtype=bool)]):
            continue
        home = fractional @ matrix
        if not _all_edges_have_home_contacts(molecule.graph, records, home):
            continue

        molecule.positions[:] = home
        if KEY_IMAGE_SHIFT in molecule.arrays:
            molecule.arrays[KEY_IMAGE_SHIFT][:] = 0
        for i, j, edge in molecule.graph.edges(data=True):
            vector = home[max(i, j)] - home[min(i, j)]
            edge.update(
                vector=vector,
                distance=float(np.linalg.norm(vector)),
                image_shift=np.zeros(3, dtype=int),
            )


def _all_edges_have_home_contacts(graph, records, home):
    pairs = set()
    for record in records:
        i, j = record.left_local_index, record.right_local_index
        if i == j or not graph.has_edge(i, j):
            return False
        vector = home[j] - home[i]
        if any(record.right_image_shift):
            vector = -vector
        else:
            pairs.add(tuple(sorted((i, j))))
        if not np.allclose(vector, record.vector_A, rtol=0, atol=BOND_IMAGE_RESIDUAL):
            return False
    return len(pairs) == graph.number_of_edges()
