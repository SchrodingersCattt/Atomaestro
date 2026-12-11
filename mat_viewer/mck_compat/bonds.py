"""Reoriented bond records that MolCrysKit 0.9.0 leaves in the old frame."""

from __future__ import annotations

import numpy as np
from molcrys_kit.constants.config import KEY_IMAGE_SHIFT

from ..effects.errors import ValidationError
from ..structure.connectivity import BOND_IMAGE_RESIDUAL
from .registry import PIN, require_supported_molcryskit


def rewrite_reoriented_bond_records(inputs, crystal, rotation):
    """Transform declared bonds and integer images into the reoriented basis.

    MolCrysKit {pin} retains the input Cartesian vectors in the legacy
    per-molecule bond records after reorientation. A boundary vector must
    rotate with the sites. The original directed vector and identities are
    kept. A non-integer image residual is rejected.
    """.format(pin=PIN)
    require_supported_molcryskit()
    by_id = {site.site_id: site for site in crystal.get_site_records()}
    inverse = np.linalg.inv(crystal.lattice)
    for molecule in crystal.molecules:
        fractions = np.asarray(molecule.positions) @ inverse
        cells = np.floor(fractions + 1e-10).astype(int)
        molecule.set_array(KEY_IMAGE_SHIFT, cells)
        molecule.info["bond_records"] = []
    for bond in inputs.snapshot.bonds:
        left, right = by_id[bond.left_site_id], by_id[bond.right_site_id]
        molecule = crystal.molecules[left.molecule_index]
        vector = np.asarray(bond.vector_A) @ rotation
        delta = np.subtract(right.cartesian_position_A, left.cartesian_position_A) @ inverse
        cells = molecule.arrays[KEY_IMAGE_SHIFT]
        shift = vector @ inverse - delta + cells[right.local_index] - cells[left.local_index]
        image = np.rint(shift).astype(int)
        if not np.allclose(image, shift, atol=BOND_IMAGE_RESIDUAL, rtol=0):
            raise ValidationError(
                "the rotated source bond does not reach an integer image of its endpoint"
            )
        molecule.info["bond_records"].append(
            {
                "left": left.global_index,
                "right": right.global_index,
                "vector": vector.tolist(),
                "right_image_shift": image.tolist(),
                "role": bond.role,
            }
        )
        if molecule.graph.has_edge(left.local_index, right.local_index):
            molecule.graph[left.local_index][right.local_index].update(
                vector=vector.copy(), image_shift=image, distance=bond.distance_A
            )
