"""Per-output site ancestry for scientific construction and property propagation."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from numbers import Integral

import numpy as np

from ..structure.connectivity import integer_image
from .errors import ValidationError


def source_ref_token(snapshot) -> str | None:
    """Stable parent token recorded on each lineage edge."""
    if snapshot is None:
        return None
    ref = snapshot.ref
    return f"{ref.id}:{ref.revision}:{ref.frame_ref}"


def _matrix_tuple(transform) -> tuple[tuple[float, float, float], ...]:
    matrix = np.asarray(transform, dtype=float)
    if matrix.shape != (3, 3) or not np.all(np.isfinite(matrix)):
        raise ValidationError("cartesian_transform must be a finite 3x3 matrix")
    return tuple(tuple(float(value) for value in row) for row in matrix)


@dataclass(frozen=True, slots=True)
class SiteLineage:
    """One output site, its optional parent site and its per-copy transformation."""

    output_site_id: str
    source_ref: str | None
    source_site_id: str | None
    image_shift: tuple[int, int, int]
    cartesian_transform: tuple[tuple[float, float, float], ...] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.output_site_id, str) or not self.output_site_id:
            raise ValidationError("lineage requires an output_site_id")
        if self.source_site_id is not None and (
            not isinstance(self.source_site_id, str) or not self.source_site_id or not self.source_ref
        ):
            raise ValidationError("lineage requires a source_ref for each source_site_id")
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
            "image_shift": list(self.image_shift),
            "cartesian_transform": None if transform is None else [list(row) for row in transform],
        }

    @classmethod
    def from_dict(cls, payload: Mapping) -> SiteLineage:
        required = {"output_site_id", "source_ref", "source_site_id", "image_shift"}
        if not isinstance(payload, Mapping) or not required.issubset(payload):
            raise ValidationError("incomplete site lineage edge")
        return cls(
            output_site_id=payload["output_site_id"],
            source_ref=payload["source_ref"],
            source_site_id=payload["source_site_id"],
            image_shift=payload["image_shift"],
            cartesian_transform=payload.get("cartesian_transform"),
        )


def orientations_for_unique_sources(index_map: Sequence[int | None], lineage: Sequence[SiteLineage]) -> dict:
    """Project rotations onto a source-keyed map only for one-to-one edges."""
    counts = Counter(index_map)
    return {
        source: edge.cartesian_transform
        for source, edge in zip(index_map, lineage, strict=True)
        if source is not None and counts[source] == 1 and edge.cartesian_transform is not None
    }


@dataclass(frozen=True)
class ValidatedLineage:
    """Edges bound to a concrete input/output pair, and their compatibility views."""

    edges: tuple[SiteLineage, ...]
    index_map: list[int | None]
    mappings: list[dict]


def _legacy_edges(mappings, outputs, ref):
    """Migrate a record written before all operations emitted lineage."""
    if mappings is None or len(mappings) != len(outputs):
        raise ValidationError("one site mapping is required for each output without lineage")
    edges = []
    for row, site in zip(mappings, outputs):
        if not isinstance(row, Mapping) or "source_site_id" not in row or "output_site_id" not in row:
            raise ValidationError("legacy site mapping requires explicit source and output site IDs")
        source = row["source_site_id"]
        shift = row.get("image", site.image_shift)
        edges.append(SiteLineage(row["output_site_id"], ref if source is not None else None,
                                 source, (0, 0, 0) if shift is None else shift))
    return edges


def _check_index(value, expected, name):
    if value is None and expected is None:
        return
    if isinstance(value, bool) or not isinstance(value, Integral) or value != expected:
        raise ValidationError(f"{name} conflicts with site lineage")


def _mapping_view(row, edge, source_index, output_index, command):
    """Check a supplied compatibility row, then project it from the edge."""
    if row is not None:
        if not isinstance(row, Mapping) or (
            "source_site_id" not in row or row["source_site_id"] != edge.source_site_id
            or row.get("output_site_id") != edge.output_site_id
        ):
            raise ValidationError("mapping site IDs conflict with lineage")
        if "source_ref" in row and row["source_ref"] != edge.source_ref:
            raise ValidationError("mapping source_ref conflicts with lineage")
        for key in ("image", "image_shift"):
            if key in row and tuple(integer_image(row[key])) != edge.image_shift:
                raise ValidationError("mapping image conflicts with lineage")
        if "cartesian_transform" in row:
            rotation = row["cartesian_transform"]
            if (None if rotation is None else _matrix_tuple(rotation)) != edge.cartesian_transform:
                raise ValidationError("mapping Cartesian transform conflicts with lineage")
        for key, expected in (("source_global_index", source_index), ("output_global_index", output_index)):
            if key in row:
                _check_index(row[key], expected, key)
    mapping = dict(row or {})
    mapping.update(source_site_id=edge.source_site_id, output_site_id=edge.output_site_id,
                   source_global_index=source_index, output_global_index=output_index, image=list(edge.image_shift))
    if command is not None:
        mapping.setdefault("command", command)
    return mapping


def _bind_legacy_orientations(edges, indices, cache, *, legacy):
    # Old source-keyed Cartesian maps can only identify a unique output.
    counts = Counter(indices)
    positions = {source: i for i, source in enumerate(indices) if counts[source] == 1}
    for key, rotation in cache.items():
        # JSON object keys were serialized as decimal strings.
        source = int(key) if isinstance(key, str) and key.isdecimal() else key
        if isinstance(source, bool) or not isinstance(source, Integral) or source not in positions:
            raise ValidationError("source-keyed orientation requires a unique output site in the lineage")
        i = positions[source]
        transform = _matrix_tuple(rotation)
        if legacy:
            edges[i] = replace(edges[i], cartesian_transform=transform)
        elif edges[i].cartesian_transform != transform:
            raise ValidationError("source-keyed orientation conflicts with lineage")


def validate_lineage(outcome, snapshot) -> ValidatedLineage:
    """Bind every edge by ID to the pinned source and actual output order.

    Old structure members and native operation adapters can supply positional
    maps. Check their claims at this boundary, including when no properties
    were requested. Return both compatibility views from the verified edges.
    """
    outputs = list(outcome.crystal.get_site_records())
    ref = source_ref_token(snapshot)
    source_indices = {s.site_id: s.global_index for s in snapshot.sites} if snapshot else {}
    if snapshot and len(source_indices) != len(snapshot.sites):
        raise ValidationError("duplicate input site IDs cannot identify lineage")
    if len({s.site_id for s in outputs}) != len(outputs):
        raise ValidationError("duplicate output site IDs cannot identify lineage")
    for name, rows in (("mappings", outcome.mappings), ("index_map", outcome.index_map)):
        if rows is not None and len(rows) != len(outputs):
            raise ValidationError(f"{name} length conflicts with site lineage")
    legacy = outcome.lineage is None
    edges = _legacy_edges(outcome.mappings, outputs, ref) if legacy else list(outcome.lineage)
    if len(edges) != len(outputs):
        raise ValidationError("one lineage edge is required for each output site")

    indices = []
    for i, (edge, site) in enumerate(zip(edges, outputs)):
        if edge.output_site_id != site.site_id:
            raise ValidationError("lineage output_site_id differs from the output site at its position")
        source = edge.source_site_id
        if edge.source_ref is not None and edge.source_ref != ref:
            raise ValidationError("lineage source_ref differs from the declared input revision")
        if source is not None and (edge.source_ref != ref or source not in source_indices):
            raise ValidationError("lineage source_site_id does not belong to the declared input revision")
        # Early per-pose records also tagged newly created sites with the launch revision.
        if source is None and edge.source_ref is not None:
            edges[i] = replace(edge, source_ref=None)
        source_index = source_indices.get(source)
        if outcome.index_map is not None:
            _check_index(outcome.index_map[i], source_index, "index_map")
        indices.append(source_index)

    if outcome.site_orientations:
        _bind_legacy_orientations(edges, indices, outcome.site_orientations, legacy=legacy)
    mappings = [
        _mapping_view(outcome.mappings[i] if outcome.mappings is not None else None, edge,
                      indices[i], site.global_index, outcome.provenance.get("command"))
        for i, (edge, site) in enumerate(zip(edges, outputs))
    ]
    return ValidatedLineage(tuple(edges), indices, mappings)


def attach_transforms(outcome, snapshot, transforms: Sequence) -> None:
    """Attach each Cartesian transform to its own verified output site."""
    bound = validate_lineage(outcome, snapshot)
    if len(transforms) != len(bound.edges):
        raise ValidationError("one Cartesian transform is required per output site")
    outcome.lineage = tuple(replace(edge, cartesian_transform=transform)
                            for edge, transform in zip(bound.edges, transforms))
    outcome.site_orientations = orientations_for_unique_sources(bound.index_map, outcome.lineage)


def attach_uniform_transform(outcome, snapshot, transform) -> None:
    """Apply one Cartesian transform to every output site as its own edge."""
    attach_transforms(outcome, snapshot, [transform] * len(outcome.crystal.get_site_records()))
