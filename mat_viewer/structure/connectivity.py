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

    The projected image must satisfy the periodic geometric identity. A
    residual that is not integer-valued raises ``BondImageError`` instead of
    being rounded onto a neighbouring cell.
    """
    site_image_shifts = {
        int(record.global_index): integer_image(record.image_shift, what="site image shift")
        for record in site_records
    }
    inverse_lattice = np.linalg.inv(crystal.lattice) if source_atoms is not None else None

    def image_shift(record):
        left, right = int(record.left_global_index), int(record.right_global_index)
        if source_atoms is None:
            stored = integer_image(record.right_image_shift, what="bond image shift")
            return integer_image(
                stored + site_image_shifts[right] - site_image_shifts[left],
                what="projected bond image",
            ).tolist()
        # A CIF crystal may already contain an unwrapped molecule. Express
        # the authoritative bond vector in this loader's stored-site frame.
        # This changes the image origin only; no neighbours are inferred.
        displacement = np.asarray(record.vector_A, dtype=float) @ inverse_lattice
        delta = np.asarray(source_atoms[right]["frac"], dtype=float) - np.asarray(
            source_atoms[left]["frac"], dtype=float
        )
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
