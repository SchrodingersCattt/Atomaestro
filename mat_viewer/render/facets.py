"""Flat facets and facet-bounding edges of a convex polyhedral shell."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import numpy as np

# A face whose area is below this fraction of the squared shell size has no
# reliable normal.
_DEGENERATE_AREA = 1e-12
# Below this threshold (degrees) a split pass keeps every face on its own.
_SMALLEST_SPLIT_ANGLE = 1e-6


def _face_rings(faces: Sequence[Sequence[Any]], vertex_count: int) -> list[list[int]]:
    rings: list[list[int]] = []
    for face in faces:
        ring: list[int] = []
        for value in face:
            if isinstance(value, (bool, np.bool_)):
                raise ValueError("polyhedron face indices must be integers")
            try:
                index = int(value)
            except (TypeError, ValueError) as exc:
                raise ValueError("polyhedron face indices must be integers") from exc
            if index != value:
                raise ValueError("polyhedron face indices must be integers")
            ring.append(index)
        if len(ring) < 3:
            raise ValueError("every polyhedron face needs at least three vertices")
        if min(ring) < 0 or max(ring) >= vertex_count:
            raise ValueError("polyhedron face contains an out-of-range vertex")
        rings.append(ring)
    if not rings:
        raise ValueError("a polyhedron needs at least one face")
    return rings


def _angles_deg(first: np.ndarray, second: np.ndarray) -> np.ndarray:
    """Angle between unit vectors, exact zero for identical directions."""
    return np.degrees(np.arccos(np.clip(first @ second.T, -1.0, 1.0)))


def _components(
    members: list[int],
    links: list[tuple[int, int]],
    normals: np.ndarray,
    angle: float,
) -> list[list[int]]:
    """Connected components of ``members`` over links bent less than ``angle``."""
    parent = {item: item for item in members}

    def root(item: int) -> int:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    for first, second in links:
        if first in parent and second in parent:
            bend = float(_angles_deg(normals[first], normals[second]))
            if bend < angle:
                parent[root(second)] = root(first)
    grouped: dict[int, list[int]] = {}
    for item in members:
        grouped.setdefault(root(item), []).append(item)
    return list(grouped.values())


def _is_flat(group: list[int], area_vectors: np.ndarray, normals: np.ndarray, angle: float) -> bool:
    """Every face lies within ``angle`` of the group's area-weighted normal."""
    if len(group) == 1:
        return True
    total = area_vectors[group].sum(axis=0)
    span = float(np.linalg.norm(area_vectors[group], axis=1).sum())
    length = float(np.linalg.norm(total))
    if length <= 1e-9 * span:
        return False
    deviation = _angles_deg(normals[group], total / length)
    return bool(np.all(deviation < angle))


def _flat_groups(
    members: list[int],
    links: list[tuple[int, int]],
    area_vectors: np.ndarray,
    normals: np.ndarray,
    angle: float,
) -> list[list[int]]:
    """Split ``members`` into flat facets.

    Bending below ``angle`` between neighbours is not transitive: a ring of
    faces that each bend by a little closes into a curved band. A component
    that is not flat as a whole is split again at half the threshold, down to
    single faces, so the result depends on the geometry and not on face order.
    """
    if angle < _SMALLEST_SPLIT_ANGLE:
        return [[item] for item in members]
    result: list[list[int]] = []
    for group in _components(members, links, normals, angle):
        if _is_flat(group, area_vectors, normals, angle):
            result.append(group)
        else:
            result.extend(_flat_groups(group, links, area_vectors, normals, angle / 2.0))
    return result


def polyhedron_facets(
    vertices: Any,
    faces: Sequence[Sequence[int]],
    *,
    feature_angle: float,
) -> tuple[list[list[int]], np.ndarray, list[tuple[int, int]]]:
    """Group neighbouring faces of a convex shell into flat facets.

    Hull triangulations split every non-triangular facet along a diagonal, and
    a distorted shell leaves the two halves slightly out of plane. Faces that
    share an edge are merged into one facet only when every face of the facet
    lies within ``feature_angle`` degrees of the facet's area-weighted outward
    normal. ``feature_angle=0`` merges nothing.

    Returns ``(groups, normals, edges)``: the face indices of each facet in
    ascending order, sorted by first face; one unit outward normal per facet;
    and the sorted vertex index pairs that bound a facet. Outward is measured
    from the vertex centroid, so the shell is assumed to be convex. Raises
    ``ValueError`` for non-finite vertices, an empty face list, non-integer or
    out-of-range indices, and faces with zero area.
    """
    points = np.asarray(vertices, dtype=float)
    if points.ndim != 2 or points.shape[1:] != (3,) or not np.all(np.isfinite(points)):
        raise ValueError("polyhedron vertices must have shape (N, 3)")
    angle = float(feature_angle)
    if not np.isfinite(angle) or not 0.0 <= angle < 180.0:
        raise ValueError("feature_angle must lie in [0, 180)")
    rings = _face_rings(faces, len(points))

    centre = points.mean(axis=0)
    # Newell's method: twice the face area times its normal, for any polygon.
    area_vectors = np.zeros((len(rings), 3))
    for index, ring in enumerate(rings):
        corners = points[ring] - centre
        vector = np.cross(corners, np.roll(corners, -1, axis=0)).sum(axis=0)
        if vector @ corners.mean(axis=0) < 0.0:
            vector = -vector
        area_vectors[index] = vector
    lengths = np.linalg.norm(area_vectors, axis=1)
    size = float(np.ptp(points, axis=0).max())
    if np.any(lengths <= _DEGENERATE_AREA * max(size, 1e-300) ** 2):
        raise ValueError("polyhedron face has zero area")
    normals = area_vectors / lengths[:, None]

    adjacency: dict[tuple[int, int], list[int]] = {}
    for index, ring in enumerate(rings):
        for position, first in enumerate(ring):
            second = ring[(position + 1) % len(ring)]
            adjacency.setdefault(tuple(sorted((first, second))), []).append(index)

    members = list(range(len(rings)))
    if angle == 0.0:
        groups = [[item] for item in members]
    else:
        links = [
            (shared[0], other)
            for shared in adjacency.values()
            for other in shared[1:]
        ]
        groups = _flat_groups(members, links, area_vectors, normals, angle)
    groups = sorted((sorted(group) for group in groups), key=lambda group: group[0])
    group_of = {face: number for number, group in enumerate(groups) for face in group}
    group_normals = np.asarray([area_vectors[group].sum(axis=0) for group in groups])
    group_normals /= np.linalg.norm(group_normals, axis=1, keepdims=True)
    edges = sorted(
        edge
        for edge, shared in adjacency.items()
        if len(shared) == 1 or len({group_of[face] for face in shared}) > 1
    )
    return groups, group_normals, edges


__all__ = ["polyhedron_facets"]
