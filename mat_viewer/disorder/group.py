"""Ask MolCrysKit for the alternatives once, at load, and store them per atom.

Which sites compete is decided by
:func:`molcrys_kit.analysis.disorder.group_disorder`; this module only hands it
the CIF tags as written and copies the identifiers onto the atom records.
"""

from __future__ import annotations

from typing import Any, Sequence

import numpy as np

from .model import RECORD_KEY, occupancy, site_tags


def resolve(atoms: Sequence[dict[str, Any]], lattice) -> int:
    """Write the disorder record of every atom that has alternatives.

    Every such atom is also marked ``is_disordered``, whether its alternative
    was written in the CIF or inferred, and also when its assembly holds only
    one alternative (the partner was not modelled): it is then drawn with its
    occupancy. A fully occupied one stays opaque for the same reason.

    ``lattice`` has the cell vectors as rows; ``None`` for a structure that does
    not repeat. Returns the number of atoms whose CIF tags name no group and
    that MolCrysKit grouped by geometry.
    """
    for atom in atoms:
        atom.pop(RECORD_KEY, None)
    # A record without coordinates can only be read from its tags.
    if any("cart" not in atom for atom in atoms):
        return 0
    tags = [site_tags(atom) for atom in atoms]
    # Nothing competes without a partial site or a written group.
    if all(
        occupancy(atom) >= 0.999 and group in (".", "?", "0")
        for atom, (_assembly, group) in zip(atoms, tags)
    ):
        return 0
    from molcrys_kit.analysis.disorder import group_disorder

    grouping = group_disorder(_ase_atoms(atoms, tags, lattice))
    assemblies = {entry.assembly_id: entry for entry in grouping.assemblies}
    inferred = 0
    for atom, (_assembly, group), site in zip(atoms, tags, grouping.sites):
        tagged = group not in (".", "?", "0")
        if site.alternative_id is None:
            if tagged:
                # MolCrysKit found the site in every alternative: say so, or
                # the tags would be read again.
                atom[RECORD_KEY] = {
                    "assembly": "", "alternative": None, "provenance": None,
                }
            continue
        assembly = assemblies[site.assembly_id]
        entry = {"assembly": site.assembly_id, "alternative": site.alternative_id}
        if tagged:
            negative = group.startswith("-") and len(group) > 1
            entry["provenance"] = "symmetry" if negative else "cif_part"
            if assembly.ambiguous:
                entry["ambiguous"] = True
        else:
            inferred += 1
            entry["provenance"] = assembly.source
            if not assembly.shared_site:
                entry["ambiguous"] = assembly.ambiguous
        atom["is_disordered"] = True
        atom[RECORD_KEY] = entry
    return inferred


def _ase_atoms(atoms, tags, lattice):
    from ase import Atoms

    positions = np.array([atom["cart"] for atom in atoms], dtype=float)
    frame = Atoms(
        symbols=[atom["elem"] for atom in atoms],
        positions=positions,
        cell=None if lattice is None else np.asarray(lattice, dtype=float),
        pbc=lattice is not None,
    )
    columns = {
        "occupancy": [occupancy(atom) for atom in atoms],
        "assembly": [assembly for assembly, _group in tags],
        "disorder_group": [group for _assembly, group in tags],
        "label": [str(atom.get("label") or atom["elem"]) for atom in atoms],
        "sym_op_index": [int(atom.get("_symop_index", 0) or 0) for atom in atoms],
        "site_symmetry_order": [
            int(atom.get("_site_symmetry_order", 1) or 1) for atom in atoms
        ],
    }
    for name, values in columns.items():
        frame.set_array(name, np.array(values))
    return frame
