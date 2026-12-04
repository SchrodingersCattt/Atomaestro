"""Shared participant, site-image, segment and search-budget models."""

from __future__ import annotations

from math import ceil, isfinite, prod
from typing import Annotated, Any

import numpy as np
from pydantic import BaseModel, Field

from .contracts import Product


Positive = Annotated[float, Field(gt=0)]
Angle = Annotated[float, Field(ge=0, le=180)]
Image = Annotated[list[int], Field(min_length=3, max_length=3)]
Point = Annotated[list[float], Field(min_length=3, max_length=3)]
MAX_PAIR_IMAGES = 2_000_000


class Segment(BaseModel):
    id: str
    kind: str
    subtype: str | None = None
    start_A: Point
    end_A: Point


class Participant(BaseModel):
    molecule_index: int
    site_ids: list[str]
    image: Image
    position_A: Point
    source: dict[str, Any]


def molecule_indices(snapshot, site_ids):
    by_id = {s.site_id: s.molecule_index for s in snapshot.sites}
    unknown = set(site_ids).difference(by_id)
    if unknown:
        raise ValueError(f"unknown source site IDs: {sorted(unknown)}")
    return {by_id[site_id] for site_id in site_ids}


def search_budget(inputs, radius):
    """Bound the molecule × molecule × image search before MCK allocates its tables."""
    periodic = np.asarray(inputs.snapshot.pbc)
    images = 1
    if periodic.any():
        reciprocal = np.linalg.inv(np.asarray(inputs.snapshot.lattice))[:, periodic]
        spans = np.linalg.norm(reciprocal, axis=0)
        if not isfinite(radius) or any(
            radius > MAX_PAIR_IMAGES / span for span in spans
        ):
            return Product(
                {
                    "reason": "Periodic search exceeds the workbench pair-image limit",
                    "max_pair_images": MAX_PAIR_IMAGES,
                },
                status="rejected",
            )
        images = prod(2 * ceil(radius * span) + 3 for span in spans)
    estimate = len(inputs.crystal.molecules) ** 2 * images
    if estimate > MAX_PAIR_IMAGES:
        return Product(
            {
                "reason": "Periodic search exceeds the workbench pair-image limit",
                "max_pair_images": MAX_PAIR_IMAGES,
                "estimated_pair_images": estimate,
            },
            status="rejected",
        )
    return None
