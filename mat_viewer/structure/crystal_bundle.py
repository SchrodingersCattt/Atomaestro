"""Project a MolCrysKit crystal into a loader bundle without a CIF round-trip.

Render planning calls this module. It does not import the effect session.
"""

from __future__ import annotations

import numpy as np


def loaded_crystal_from_crystal(
    crystal,
    *,
    name: str,
    title: str | None = None,
    source: str = "operation",
):
    """Build a render bundle from an existing crystal without a CIF round-trip."""

    from ..loader.bundle_builder import build_loaded_crystal_from_atoms
    from ..loader.disorder import crystal_disorder_atoms
    from .cif_parse import _raw_atoms_from_crystal, cell_from_matrix
    from .molcrys_bridge import analyze_crystal

    matrix = np.asarray(crystal.lattice, dtype=float).copy()
    scientific_source = crystal
    embedding = {}
    if np.linalg.matrix_rank(matrix) < 3:
        from .ase_source import display_embedding

        _, matrix, origin, _ = display_embedding(crystal.to_ase())
        crystal = crystal.copy()
        crystal.lattice = matrix
        for molecule in crystal.molecules:
            molecule.positions -= origin
            molecule.set_cell(matrix, scale_atoms=False)
            for key in ("frac_x", "frac_y", "frac_z"):
                molecule.set_array(key, None)
        embedding = {"has_lattice": False, "synthetic_cell": True, "origin_shift": origin.tolist()}
    raw_atoms = crystal_disorder_atoms(
        [dict(atom) for atom in _raw_atoms_from_crystal(crystal)], crystal
    )
    analysis = analyze_crystal(crystal, source_atoms=raw_atoms)
    bundle = build_loaded_crystal_from_atoms(
        name=name,
        source_path="",
        raw_atoms=raw_atoms,
        cell=cell_from_matrix(matrix),
        M=matrix,
        title=title or name,
        source=source,
        molcrys_analysis=analysis,
    )
    pbc = [bool(value) for value in crystal.pbc]
    bundle.scene = dict(bundle.scene)
    bundle.scene.update(embedding)
    bundle.crystal = scientific_source
    bundle.scene["pbc"] = list(pbc)
    bundle.scene["scientific_source"] = "molecular-crystal"
    return bundle
