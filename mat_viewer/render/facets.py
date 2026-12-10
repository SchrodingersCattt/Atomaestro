"""Flat facets and facet-bounding edges of a convex polyhedral shell."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import numpy as np


def polyhedron_facets(
    vertices: Any,
    faces: Sequence[Sequence[int]],
    *,
    feature_angle: float,
) -> tuple[list[list[int]], np.ndarray, list[tuple[int, int]]]:
    """Group neighbouring faces of a convex shell into flat facets.

    Hull triangulations split every non-triangular facet along a diagonal, and
    a distorted shell leaves the two halves slightly out of plane. Faces that
    share an edge and whose outward normals differ by less than
    ``feature_angle`` degrees are treated as one facet.

    Returns ``(groups, normals, edges)``: the face indices of each facet, one
    unit outward normal per facet, and the sorted vertex index pairs that bound
    a facet. Outward is measured from the vertex centroid, so the shell is
    assumed to be convex.
    """
    points = np.asarray(vertices, dtype=float)
    if points.ndim != 2 or points.shape[1:] != (3,) or not np.all(np.isfinite(points)):
        raise ValueError("polyhedron vertices must have shape (N, 3)")
    angle = float(feature_angle)
    if not np.isfinite(angle) or not 0.0 <= angle < 180.0:
        raise ValueError("feature_angle must lie in [0, 180)")
    rings = [[int(value) for value in face] for face in faces]
    if any(len(ring) < 3 for ring in rings):
        raise ValueError("every polyhedron face needs at least three vertices")
    if any(min(ring) < 0 or max(ring) >= len(points) for ring in rings):
        raise ValueError("polyhedron face contains an out-of-range vertex")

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
    normals = area_vectors / np.maximum(lengths[:, None], 1e-14)

    adjacency: dict[tuple[int, int], list[int]] = {}
    for index, ring in enumerate(rings):
        for position, first in enumerate(ring):
            second = ring[(position + 1) % len(ring)]
            adjacency.setdefault(tuple(sorted((first, second))), []).append(index)

    parent = list(range(len(rings)))

    def root(item: int) -> int:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    threshold = math.cos(math.radians(angle))
    for shared in adjacency.values():
        for other in shared[1:]:
            if float(normals[shared[0]] @ normals[other]) > threshold:
                parent[root(other)] = root(shared[0])

    members: dict[int, list[int]] = {}
    for index in range(len(rings)):
        members.setdefault(root(index), []).append(index)
    groups = list(members.values())
    group_of = {face: number for number, group in enumerate(groups) for face in group}
    group_normals = np.asarray([area_vectors[group].sum(axis=0) for group in groups])
    group_normals /= np.maximum(
        np.linalg.norm(group_normals, axis=1, keepdims=True), 1e-14
    )
    edges = sorted(
        edge
        for edge, shared in adjacency.items()
        if len(shared) == 1 or len({group_of[face] for face in shared}) > 1
    )
    return groups, group_normals, edges


__all__ = ["polyhedron_facets"]
