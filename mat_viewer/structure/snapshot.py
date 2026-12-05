"""Explicit scientific materialization.

Rendered scenes are not a structure source. Callers that already hold a
scientific snapshot can rebuild a ``MolecularCrystal`` from that record.
Plotly traces, sphere centers, and display indices are rejected.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from ase import Atoms
from molcrys_kit.constants.config import (
    KEY_ASSEMBLY,
    KEY_ATOM_ID,
    KEY_DISORDER_GROUP,
    KEY_LABEL,
    KEY_OCCUPANCY,
)
from molcrys_kit.structures.crystal import MolecularCrystal
from molcrys_kit.structures.molecule import CrystalMolecule


def crystal_from_molecules(
    lattice,
    molecules: list,
    *,
    pbc: tuple[bool, bool, bool],
    metadata: dict | None = None,
    calc_results: dict | None = None,
) -> MolecularCrystal:
    """Construct a crystal from caller-owned molecule copies."""

    return MolecularCrystal(
        np.asarray(lattice, dtype=float).copy(),
        molecules,
        pbc=tuple(bool(value) for value in pbc),
        metadata=dict(metadata or {}),
        calc_results=calc_results,
    )


def molecular_crystal_from_scene(scene: dict[str, Any]):
    """Rebuild a crystal from an explicit scientific snapshot.

    A scene that only contains rendered atoms is rejected. Passing
    ``scientific_snapshot`` with lattice, sites, and site ids is the
    supported bridge; it does not infer atoms from meshes.
    """

    payload = scene.get("scientific_snapshot") if isinstance(scene, dict) else None
    if not isinstance(payload, dict) or not payload.get("sites") or not payload.get("lattice"):
        raise ValueError(
            "rendered scenes are not a scientific structure source; "
            "commit through EffectSession or pass scientific_snapshot"
        )
    lattice = np.asarray(payload["lattice"], dtype=float)
    pbc = tuple(bool(value) for value in payload.get("pbc", (True, True, True)))
    grouped: dict[int, list[dict[str, Any]]] = {}
    for site in payload["sites"]:
        if not isinstance(site, dict) or not site.get("site_id"):
            raise ValueError("scientific_snapshot sites require site_id")
        grouped.setdefault(int(site.get("molecule_index", 0)), []).append(site)
    molecules = []
    for _molecule_index, sites in sorted(grouped.items()):
        atoms = Atoms(
            symbols=[str(site.get("symbol") or "X") for site in sites],
            positions=np.asarray([site.get("cartesian") or (0.0, 0.0, 0.0) for site in sites], dtype=float),
            cell=lattice,
            pbc=list(pbc),
        )
        atoms.set_array(KEY_OCCUPANCY, np.asarray([float(site.get("occupancy", 1.0)) for site in sites]))
        atoms.set_array(KEY_DISORDER_GROUP, np.asarray([int(site.get("disorder_group", 0)) for site in sites], dtype=int))
        atoms.set_array(KEY_ASSEMBLY, np.array([str(site.get("disorder_assembly") or "") for site in sites]))
        atoms.set_array(KEY_LABEL, np.array([str(site.get("label") or site.get("symbol") or "X") for site in sites]))
        atoms.set_array(KEY_ATOM_ID, np.array([str(site["site_id"]) for site in sites], dtype=str))
        molecules.append(CrystalMolecule(atoms, check_pbc=False))
    return crystal_from_molecules(lattice, molecules, pbc=pbc, metadata={"source": "scientific_snapshot"})


def molecule_from_spec(
    symbols: list[str],
    positions,
    *,
    lattice,
    pbc: tuple[bool, bool, bool],
    occupancies: list[float] | None = None,
    labels: list[str] | None = None,
    site_ids: list[str] | None = None,
) -> CrystalMolecule:
    """Build one molecule without inferring extra atoms."""

    coords = np.asarray(positions, dtype=float)
    if coords.ndim != 2 or coords.shape[1] != 3 or len(symbols) != len(coords):
        raise ValueError("molecule positions must be an (N, 3) array aligned with symbols")
    atoms = Atoms(
        symbols=[str(symbol) for symbol in symbols],
        positions=coords,
        cell=np.asarray(lattice, dtype=float),
        pbc=list(pbc),
    )
    count = len(atoms)
    atoms.set_array(
        KEY_OCCUPANCY,
        np.asarray(occupancies if occupancies is not None else [1.0] * count, dtype=float),
    )
    atoms.set_array(KEY_DISORDER_GROUP, np.zeros(count, dtype=int))
    atoms.set_array(KEY_ASSEMBLY, np.array([""] * count))
    label_values = labels if labels is not None else [str(symbol) for symbol in symbols]
    atoms.set_array(KEY_LABEL, np.array([str(value) for value in label_values]))
    if site_ids is not None:
        atoms.set_array(KEY_ATOM_ID, np.array([str(value) for value in site_ids], dtype=str))
    return CrystalMolecule(atoms, check_pbc=False)


def molecule_without_locals(molecule: CrystalMolecule, drop_local: set[int]) -> CrystalMolecule | None:
    """Return a copy with explicit local indices removed, or ``None`` if empty."""

    keep = [index for index in range(len(molecule)) if index not in drop_local]
    if not keep:
        return None
    sliced = molecule[keep]
    return CrystalMolecule(sliced, check_pbc=False)


def replace_symbols(molecule: CrystalMolecule, local_symbols: dict[int, str]) -> CrystalMolecule:
    """Return a copy whose selected local indices wear new element symbols."""

    copied = molecule.copy()
    symbols = list(copied.get_chemical_symbols())
    for local_index, symbol in local_symbols.items():
        symbols[int(local_index)] = str(symbol)
    copied.set_chemical_symbols(symbols)
    return copied


__all__ = [
    "crystal_from_molecules", "molecular_crystal_from_scene", "molecule_from_spec",
    "molecule_without_locals", "replace_symbols",
]
