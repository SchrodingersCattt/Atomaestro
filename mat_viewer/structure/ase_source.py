"""Keep source-frame arrays and PBC on the atoms passed to MolCrysKit."""

from __future__ import annotations

import numpy as np
from molcrys_kit.constants.config import (
    KEY_ATOM_ID,
    KEY_FORMAL_CHARGE,
    KEY_FORMAL_CHARGE_KNOWN,
    KEY_ISOTOPE,
    KEY_U_CART,
    KEY_UISO,
)


def copy_site_annotations(atoms, raw_atoms):
    uiso = np.array(
        [np.nan if row.get("uiso") is None else row["uiso"] for row in raw_atoms],
        dtype=float,
    )
    tensors = np.full((len(raw_atoms), 9), np.nan)
    for i, row in enumerate(raw_atoms):
        if row.get("U") is not None:
            matrix = np.asarray(row["U"], dtype=float)
            if matrix.shape == (3, 3) and np.all(np.isfinite(matrix)):
                tensors[i] = matrix.reshape(9)
    atoms.set_array(KEY_UISO, uiso)
    atoms.set_array(KEY_U_CART, tensors)
    isotopes = [row.get("_mck_isotope") for row in raw_atoms]
    charges = [row.get("_mck_formal_charge") for row in raw_atoms]
    if any(value is not None for value in isotopes):
        atoms.set_array(
            KEY_ISOTOPE, np.array([value or 0 for value in isotopes], dtype=int)
        )
    if any(value is not None for value in charges):
        atoms.set_array(
            KEY_FORMAL_CHARGE, np.array([value or 0 for value in charges], dtype=int)
        )
        atoms.set_array(
            KEY_FORMAL_CHARGE_KNOWN, np.array([value is not None for value in charges])
        )


def apply_source_fields(atoms, source):
    """The supplied ASE frame owns values; the view may have a padded cell."""
    atoms.set_pbc(source.pbc)
    atoms.info.update(source.info)
    for key, values in source.arrays.items():
        if key in {"numbers", "positions"}:
            continue
        # Replacing an existing ASE array in place keeps its original dtype,
        # which truncates longer labels and IDs. Install an owned source copy.
        atoms.set_array(key, None)
        atoms.new_array(key, np.asarray(values).copy())
    if KEY_ATOM_ID not in atoms.arrays and "site_id" in source.arrays:
        atoms.new_array(KEY_ATOM_ID, np.asarray(source.arrays["site_id"], dtype=str))


def mck_frame(source, view_atoms):
    """Restore MolCrysKit's own ExtXYZ columns without fabricating site/image arrays."""
    from molcrys_kit.structures import MolecularCrystal

    groups = source.arrays.get("molecule_index")
    if groups is None or (
        KEY_ATOM_ID not in source.arrays and "_molcrys_bond_records" not in source.info
    ):
        return None
    ids = np.unique(groups)
    if (
        groups.shape != (len(source),)
        or not np.issubdtype(groups.dtype, np.integer)
        or not np.array_equal(ids, np.arange(len(ids)))
    ):
        if "_molcrys_bond_records" in source.info:
            raise ValueError(
                "a native ExtXYZ bond table requires contiguous molecular indices"
            )
        return None
    frame = source.copy()
    frame.set_cell(view_atoms.cell)
    frame.positions = view_atoms.positions.copy()
    if source.calc is not None:
        from ase.calculators.singlepoint import SinglePointCalculator

        frame.calc = SinglePointCalculator(frame, **source.calc.results)
    return MolecularCrystal.from_ase_atoms(frame)


def undo_display_embedding(crystal, source, origin_shift):
    """Recover source Cartesian coordinates and the original incomplete cell."""
    result = crystal.copy()
    result.lattice = np.asarray(source.cell, dtype=float).copy()
    for molecule in result.molecules:
        molecule.positions += origin_shift
        molecule.set_cell(result.lattice, scale_atoms=False)
    return result


def display_embedding(atoms):
    """Return display coordinates/cell, original origin and source cell rank."""
    positions = np.asarray(atoms.get_positions(), dtype=float)
    matrix = np.asarray(atoms.cell.array, dtype=float)
    has_lattice = bool(abs(np.linalg.det(matrix)) > 1e-8)
    origin = np.zeros(3, dtype=float)
    if not has_lattice:
        if any(atoms.pbc):
            periodic = matrix[np.asarray(atoms.pbc, dtype=bool)]
            if np.linalg.matrix_rank(periodic) != len(periodic):
                raise ValueError(
                    "periodic directions require independent source cell vectors"
                )
            from ase.cell import Cell

            # ASE completes a zero row. An otherwise valid slab can instead
            # contain a redundant nonperiodic row in the periodic plane.
            view = matrix.copy()
            basis = list(periodic)
            for axis in np.flatnonzero(~np.asarray(atoms.pbc)):
                if np.linalg.matrix_rank([*basis, view[axis]]) > len(basis):
                    basis.append(view[axis])
                else:
                    view[axis] = 0
            matrix = np.asarray(Cell(view).complete())
        elif len(positions):
            padding_A = 5.0
            origin = positions.min(axis=0) - padding_A
            spans = np.maximum(np.ptp(positions, axis=0), 1.0)
            positions = positions - origin
            matrix = np.diag(spans + 2.0 * padding_A)
        else:
            matrix = np.eye(3)
    return positions, matrix, origin, has_lattice
