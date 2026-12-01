"""Read MolCrysKit bond role and connectivity regime for display.

MatterVis does not classify elements. These helpers only copy the public
fields ``BondRecord.role`` and ``MolecularCrystal.get_connectivity_report()``.
"""

from __future__ import annotations

import numpy as np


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
    """Keep the MCK image shift and express each edge in the stored-site basis."""
    site_image_shifts = {
        int(record.global_index): np.asarray(record.image_shift, dtype=int)
        for record in site_records
    }
    inverse_lattice = np.linalg.inv(crystal.lattice) if source_atoms is not None else None

    def image_shift(record):
        left, right = int(record.left_global_index), int(record.right_global_index)
        if source_atoms is None:
            return (
                np.asarray(record.right_image_shift)
                + site_image_shifts[right] - site_image_shifts[left]
            ).tolist()
        # A CIF crystal may already contain an unwrapped molecule. Express
        # the authoritative bond vector in this loader's stored-site frame.
        # This changes the image origin only; no neighbours are inferred.
        displacement = np.asarray(record.vector_A) @ inverse_lattice
        delta = source_atoms[right]["frac"] - np.asarray(source_atoms[left]["frac"])
        return np.rint(displacement - delta).astype(int).tolist()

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
