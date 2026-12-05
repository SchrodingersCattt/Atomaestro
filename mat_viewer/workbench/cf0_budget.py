"""Placement-trial and periodic clash ceilings for interactive CF0 work."""

from __future__ import annotations

from math import ceil, isfinite, prod

import numpy as np


MAX_ORIENTATION_SAMPLES = 256
MAX_SITE_TRIALS = 2_000_000


class LimitError(ValueError):
    """The interactive worker would exceed its placement budget."""


def check_budget(inputs, sites, policies):
    from molcrys_kit.constants import get_atomic_radius, has_atomic_radius

    samples = max(
        (p.samples if p.orientation == "sample" else 1 for p in policies), default=1
    )
    if sites * samples > MAX_SITE_TRIALS:
        raise LimitError(
            "output size and orientation samples exceed the two-million site-trial budget"
        )
    elements = set(inputs.snapshot.species_counts) | set(
        inputs.target_snapshot.species_counts
    )
    radius = max(
        (get_atomic_radius(e) for e in elements if has_atomic_radius(e)), default=0.0
    )
    cutoff = 2 * radius * max((p.clash_scale for p in policies), default=1.0)
    cell = np.asarray(inputs.snapshot.lattice)
    if not np.any(inputs.snapshot.pbc) or not np.linalg.det(cell):
        return
    reciprocal = np.linalg.norm(np.linalg.inv(cell), axis=0)[
        np.asarray(inputs.snapshot.pbc)
    ]
    if not isfinite(cutoff) or any(
        cutoff > MAX_SITE_TRIALS / span for span in reciprocal
    ):
        raise LimitError("periodic clash search exceeds the site-image budget")
    if (
        sites * prod(2 * ceil(cutoff * span) + 1 for span in reciprocal)
        > MAX_SITE_TRIALS
    ):
        raise LimitError(
            "periodic clash search exceeds the two-million site-image budget"
        )
