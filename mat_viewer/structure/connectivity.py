"""Read MolCrysKit bond role and connectivity regime for display.

MatterVis does not classify elements. These helpers only copy the public
fields ``BondRecord.role`` and ``MolecularCrystal.get_connectivity_report()``.
Projecting a bond into the stored-site frame keeps the periodic image only
when that image is already an integer lattice translation.
"""

from __future__ import annotations

import numpy as np

# Lattice-unit residual that still counts as one integer image.
# The same identity is used when a reoriented bond is checked: round only
# after ``np.allclose(image, shift, atol=BOND_IMAGE_RESIDUAL, rtol=0)``.
BOND_IMAGE_RESIDUAL = 1e-7


class BondImageError(ValueError):
    """A bond or site image is not an integer lattice translation."""


def integer_image(shift, *, what: str = "periodic image") -> np.ndarray:
    """Return a length-3 integer image, or reject a non-integer residual.

    ``np.rint`` alone would invent a neighbouring cell when the fractional
    displacement is not already an integer. Callers that fail this check do
    not receive a rounded image.
    """

    array = np.asarray(shift, dtype=float).reshape(-1)
    if array.shape != (3,) or not np.all(np.isfinite(array)):
        raise BondImageError(f"{what} must be three finite components")
    image = np.rint(array)
    if not np.allclose(image, array, atol=BOND_IMAGE_RESIDUAL, rtol=0):
        raise BondImageError(f"{what} is not an integer lattice translation")
    return image.astype(int)


def bond_role(record) -> str:
    """Return ``covalent`` or ``coordination`` from one neighbor-list edge.

    Records built before ``role`` existed, and test doubles, stay on the
    covalent default BondRecord uses.
    """
    role = getattr(record, "role", None)
    if role in {"covalent", "coordination"}:
        return str(role)
    return "covalent"


def connectivity_fields(crystal) -> tuple[str | None, int | None]:
    """Return ``(regime, max_rank)`` when the crystal exposes the report."""
    getter = getattr(crystal, "get_connectivity_report", None)
    if not callable(getter):
        return None, None
    report = getter()
    regime = getattr(report, "regime", None)
    rank = getattr(report, "max_rank", None)
    if regime not in {"molecular", "extended"}:
        return None, None
    try:
        rank_value = int(rank)
    except (TypeError, ValueError):
        return str(regime), None
    return str(regime), rank_value


def project_bond_records(crystal, site_records, bonds, source_atoms):
    """Keep the MCK image shift and express each edge in the stored-site basis.

    The projected image must satisfy the periodic geometric identity
    ``(frac[right] + image - frac[left]) @ lattice == vector_A``. It is
    derived from that identity: ``vector_A`` in lattice units minus the
    stored fractional displacement. The stored positions are
    ``source_atoms[i]["frac"]`` when given (a loader frame that may already
    hold an unwrapped molecule) and otherwise each ``SiteRecord``'s own
    ``cartesian_position_A`` in lattice units. No sign convention for
    ``SiteRecord.image_shift`` is involved. (Before MolCrysKit 0.10 the
    no-``source_atoms`` branch added ``image_shift[right] - image_shift[left]``
    to the record shift; with 0.10 records, whose shifts are already relative
    to the reference sites ``position - image_shift``, that double-counted
    the site images.) A residual that is not integer-valued raises
    ``BondImageError`` instead of being rounded onto a neighbouring cell.
    """
    # Site images are not needed for the projection, but a non-integer one
    # means the records are not a periodic snapshot at all.
    for record in site_records:
        integer_image(record.image_shift, what="site image shift")
    bonds = tuple(bonds)
    if not bonds:
        return []
    inverse_lattice = np.linalg.inv(np.asarray(crystal.lattice, dtype=float))
    if source_atoms is None:
        stored_frac = {
            int(record.global_index): np.asarray(record.cartesian_position_A, dtype=float)
            @ inverse_lattice
            for record in site_records
        }
    else:
        stored_frac = {
            index: np.asarray(atom["frac"], dtype=float)
            for index, atom in enumerate(source_atoms)
        }

    def image_shift(record):
        left, right = int(record.left_global_index), int(record.right_global_index)
        # Express the authoritative bond vector in the stored-site frame.
        # This changes the image origin only; no neighbours are inferred.
        displacement = np.asarray(record.vector_A, dtype=float) @ inverse_lattice
        delta = stored_frac[right] - stored_frac[left]
        return integer_image(displacement - delta, what="projected bond image").tolist()

    return [
        {
            "left": int(record.left_global_index),
            "right": int(record.right_global_index),
            "left_local_index": int(record.left_local_index),
            "right_local_index": int(record.right_local_index),
            "molecule_index": int(record.molecule_index),
            "left_asym_index": record.left_asym_index,
            "right_asym_index": record.right_asym_index,
            "right_image_shift": image_shift(record),
            "source_right_image_shift": list(record.right_image_shift),
            "vector": list(record.vector_A),
            "distance": float(record.distance_A),
            "role": bond_role(record),
        }
        for record in bonds
    ]
