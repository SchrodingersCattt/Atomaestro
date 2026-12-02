"""Per-edge ancestry for scientific site construction.

Symmetry and replica construction are one-to-many: one template site can
produce several output sites, each with its own image and Cartesian
transform. A map keyed only by the source index can store one rotation, so
the lineage edge is the record that property propagation reads.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from ..structure.connectivity import integer_image


def source_ref_token(snapshot) -> str | None:
    """Stable parent token recorded on each lineage edge."""

    if snapshot is None:
        return None
    ref = snapshot.ref
    return f"{ref.id}:{ref.revision}:{ref.frame_ref}"


def _matrix_tuple(transform) -> tuple[tuple[float, float, float], ...]:
    matrix = np.asarray(transform, dtype=float)
    if matrix.shape != (3, 3) or not np.all(np.isfinite(matrix)):
        raise ValueError("cartesian_transform must be a finite 3x3 matrix")
    return tuple(tuple(float(value) for value in row) for row in matrix)


@dataclass(frozen=True)
class SiteLineage:
    """One output site's ancestry.

    ``output_site_id`` is the site being produced. ``source_ref`` names the
    parent revision. ``source_site_id`` is that parent's stable site, or
    ``None`` when the output site has no parent. ``image_shift`` is the
    integer cell of this replica. ``cartesian_transform`` is the active
    Cartesian linear map for this edge, not for every copy of the source.
    """

    output_site_id: str
    source_ref: str | None
    source_site_id: str | None
    image_shift: tuple[int, int, int]
    cartesian_transform: tuple[tuple[float, float, float], ...] | None = None

    def __post_init__(self) -> None:
        shift = integer_image(self.image_shift, what="lineage image shift")
        object.__setattr__(self, "image_shift", tuple(int(value) for value in shift))
        if self.cartesian_transform is not None:
            object.__setattr__(self, "cartesian_transform", _matrix_tuple(self.cartesian_transform))

    def as_dict(self) -> dict:
        transform = self.cartesian_transform
        return {
            "output_site_id": self.output_site_id,
            "source_ref": self.source_ref,
            "source_site_id": self.source_site_id,
            "image_shift": [int(value) for value in self.image_shift],
            "cartesian_transform": None if transform is None else [list(row) for row in transform],
        }

    @classmethod
    def from_dict(cls, payload: Mapping) -> SiteLineage:
        if not isinstance(payload, Mapping):
            raise ValueError("lineage edge must be an object")
        source_ref = payload.get("source_ref")
        source_site_id = payload.get("source_site_id")
        return cls(
            output_site_id=str(payload["output_site_id"]),
            source_ref=None if source_ref is None else str(source_ref),
            source_site_id=None if source_site_id is None else str(source_site_id),
            image_shift=payload.get("image_shift") or (0, 0, 0),
            cartesian_transform=payload.get("cartesian_transform"),
        )


def orientations_for_unique_sources(index_map: Sequence[int | None], lineage: Sequence[SiteLineage]) -> dict:
    """Keep a source-keyed rotation only when that source has one output.

    A repeated source with two transforms must stay on the lineage edges.
    Collapsing those edges into one dict entry would drop one of them.
    """

    grouped: dict[int, list] = {}
    for source, edge in zip(index_map, lineage):
        if source is None or edge.cartesian_transform is None:
            continue
        grouped.setdefault(int(source), []).append(edge.cartesian_transform)
    return {source: transforms[0] for source, transforms in grouped.items() if len(transforms) == 1}


def attach_transforms(outcome, snapshot, transforms: Sequence) -> None:
    """Record one lineage edge per output site and refresh the 1:1 cache."""

    sites = list(outcome.crystal.get_site_records())
    if len(transforms) != len(sites) or len(outcome.mappings) != len(sites):
        raise ValueError("one Cartesian transform is required per output site")
    ref = source_ref_token(snapshot)
    edges = []
    for site, mapping, transform in zip(sites, outcome.mappings, transforms):
        image = getattr(site, "image_shift", None)
        edges.append(
            SiteLineage(
                output_site_id=str(mapping["output_site_id"]),
                source_ref=ref,
                source_site_id=None if mapping.get("source_site_id") is None else str(mapping["source_site_id"]),
                image_shift=(0, 0, 0) if image is None else image,
                cartesian_transform=None if transform is None else transform,
            )
        )
    outcome.lineage = tuple(edges)
    outcome.site_orientations = orientations_for_unique_sources(outcome.index_map, outcome.lineage)


def attach_uniform_transform(outcome, snapshot, transform) -> None:
    """Apply one Cartesian transform to every output site as its own edge."""

    attach_transforms(outcome, snapshot, [transform] * len(outcome.index_map))


def output_transforms(index_map: Sequence[int | None], site_orientations: Mapping | None, lineage: Sequence | None):
    """Return one Cartesian transform, or ``None``, for each output site.

    Lineage wins. The source-keyed map is only a one-to-one cache: a source
    that appears more than once cannot recover distinct transforms from it.
    """

    if lineage:
        if len(lineage) != len(index_map):
            raise ValueError(
                f"lineage has {len(lineage)} edges for {len(index_map)} output sites"
            )
        return [edge.cartesian_transform for edge in lineage]
    orientations = dict(site_orientations or {})
    counts: dict[int, int] = {}
    for source in index_map:
        if source is not None:
            counts[int(source)] = counts.get(int(source), 0) + 1
    repeated = [source for source, count in counts.items() if count > 1]
    if repeated and any(source in orientations for source in repeated):
        raise ValueError(
            "site orientations are keyed by source index and cannot represent "
            "distinct Cartesian transforms for one-to-many outputs"
        )
    return [
        None if source is None else orientations.get(int(source))
        for source in index_map
    ]


__all__ = [
    "SiteLineage",
    "attach_transforms",
    "attach_uniform_transform",
    "orientations_for_unique_sources",
    "output_transforms",
    "source_ref_token",
]
