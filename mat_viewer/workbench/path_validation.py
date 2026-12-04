"""Validate exported path frames against the mapped endpoints and full-rank cells."""

from __future__ import annotations

import numpy as np
from ase import Atoms

from ..effects.analysis import minimum_image_distances
from .path_constants import CELL_TOLERANCE_A


def raw_frames(images):
    """Accept ASE atoms or MCK crystals and return the raw Cartesian trajectory."""
    return [image if isinstance(image, Atoms) else image.to_ase() for image in images]


def validate_trajectory(inputs, options, order, images):
    """Check frame count, identities, full-rank cells and endpoint residuals.

    The documented limitation that every frame requires ``cell.rank == 3`` is
    unchanged. Returns raw frames, endpoint residuals and the target-image
    lattice shifts of the final frame.
    """
    source, target = inputs.snapshot, inputs.target_snapshot
    targets = [target.sites[i] for i in order]
    source_ids = [s.site_id for s in source.sites]
    if len(images) != options.n_images:
        raise ValueError("upstream path did not return the requested frame count")
    frames = raw_frames(images)
    source_symbols = [s.symbol for s in source.sites]
    flags = source.pbc
    for frame in frames:
        if frame.get_chemical_symbols() != source_symbols or tuple(frame.pbc) != flags:
            raise ValueError("upstream path changed element order or periodicity")
        frame_ids = frame.arrays.get("mck_atom_id")
        if frame_ids is not None and list(frame_ids) != source_ids:
            raise ValueError("upstream path changed the ordered source sites")
        if (
            not np.isfinite(frame.positions).all()
            or not np.isfinite(frame.cell).all()
            or frame.cell.rank != 3
        ):
            raise ValueError(
                "every frame requires finite coordinates and a full-rank cell"
            )
    errors = {}
    for key, frame, sites, cell in (
        ("source", frames[0], source.sites, source.lattice),
        ("target", frames[-1], targets, target.lattice),
    ):
        if not np.allclose(frame.cell, cell, rtol=0, atol=CELL_TOLERANCE_A):
            raise ValueError(f"generated {key} cell differs from the endpoint")
        delta = frame.positions - np.asarray([s.cartesian for s in sites])
        errors[key] = float(max(minimum_image_distances(delta, cell, flags)))
        if errors[key] > options.endpoint_tolerance_A:
            raise ValueError(
                f"{key} endpoint error {errors[key]:.6g} Å exceeds {options.endpoint_tolerance_A:g} Å"
            )
    shifts = np.rint(delta @ np.linalg.inv(target.lattice)).astype(int)
    shifts[:, ~np.asarray(flags, bool)] = 0
    return frames, errors, shifts, targets
