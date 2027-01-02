"""What closed convex meshes hide, for the vector painter.

An opaque closed convex surface hides its own far side and everything in the
shadow behind it, and its near facets never overlap in projection. Dropping
what cannot be seen and telling the BSP that the near facets need no mutual
order keeps a many-atom figure tractable.
Any other mesh (open, concave, translucent or cut by the depth limits)
returns ``None`` and takes the general path.
"""

from __future__ import annotations

from typing import NamedTuple

import numpy as np

# Relative to the mesh extent: welds seam vertices and absorbs the rounding
# of planar quads that were split into two triangles.
CONVEX_TOLERANCE = 1e-7


class ConvexSolid(NamedTuple):
    """Viewer side of one closed convex mesh.

    ``normals`` and ``offsets`` are the outward planes of its near facets,
    ``outline`` the half-planes ``(a, b, c)`` of its silhouette in the view
    plane, and ``facing`` the mask of near triangles.
    """

    normals: np.ndarray
    offsets: np.ndarray
    outline: np.ndarray
    box: np.ndarray
    extent: float
    facing: np.ndarray


def convex_solid(
    camera_vertices: np.ndarray,
    triangles: np.ndarray,
    *,
    perspective: bool,
    near: float,
    far: float,
) -> ConvexSolid | None:
    """The solid bounded by a mesh, or ``None`` when it is not closed and convex."""
    vertices = np.asarray(camera_vertices, dtype=float)
    faces = np.asarray(triangles, dtype=int)
    if len(faces) < 4:
        return None
    depth = -vertices[:, 2]
    if depth.min() <= near or depth.max() >= far:
        return None
    center = vertices.mean(axis=0)
    extent = float(np.abs(vertices - center).max())
    if extent <= 0.0:
        return None
    tolerance = CONVEX_TOLERANCE * extent
    _, welded = np.unique(
        np.round((vertices - center) / (10.0 * tolerance)).astype(np.int64),
        axis=0,
        return_inverse=True,
    )
    corners = welded.reshape(-1)[faces]
    solid = (
        (corners[:, 0] != corners[:, 1])
        & (corners[:, 1] != corners[:, 2])
        & (corners[:, 2] != corners[:, 0])
    )
    edges = np.sort(
        np.concatenate([corners[solid][:, pair] for pair in ([0, 1], [1, 2], [2, 0])]), axis=1
    )
    if not len(edges) or np.any(np.unique(edges, axis=0, return_counts=True)[1] != 2):
        return None
    points = vertices[faces]
    normals = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    solid &= lengths > tolerance * tolerance
    normals[solid] /= lengths[solid, None]
    offsets = np.einsum("ij,ij->i", normals, points[:, 0])
    # Point every normal away from the interior, whatever the winding.
    inward = normals @ center > offsets
    normals[inward] *= -1.0
    offsets[inward] *= -1.0
    if np.any(vertices @ normals[solid].T > offsets[solid] + 10.0 * tolerance):
        return None
    facing = -offsets > 0.0 if perspective else normals[:, 2] > 0.0
    facing &= solid
    if not facing.any():
        return None
    from scipy.spatial import ConvexHull, QhullError

    flat = view_plane(vertices, perspective=perspective)
    try:
        outline = ConvexHull(flat).equations
    except QhullError:  # seen edge-on, so it has no area to hide anything
        outline = np.empty((0, 3))
    box = np.stack((flat.min(axis=0), flat.max(axis=0)))
    return ConvexSolid(normals[facing], offsets[facing], outline, box, extent, facing)


def view_plane(camera_vertices: np.ndarray, *, perspective: bool) -> np.ndarray:
    """Coordinates in which two points coincide when one covers the other."""
    flat = camera_vertices[:, :2]
    return flat / -camera_vertices[:, 2:] if perspective else flat


def shadowed_triangles(
    vertices: np.ndarray, triangles: np.ndarray, solids, *, perspective: bool
) -> np.ndarray:
    """Mask of triangles that one opaque convex solid hides completely.

    The points behind or inside a convex solid form a convex region, so a
    region that holds three corners holds the whole triangle.
    """
    hidden = np.zeros(len(triangles), dtype=bool)
    with np.errstate(divide="ignore", invalid="ignore"):
        flat = view_plane(vertices, perspective=perspective)
    flat = np.where(vertices[:, 2:] < 0.0, flat, np.nan)
    for solid in solids:
        if not len(solid.outline):
            continue
        near = np.flatnonzero(
            (flat[:, 0] > solid.box[0, 0])
            & (flat[:, 0] < solid.box[1, 0])
            & (flat[:, 1] > solid.box[0, 1])
            & (flat[:, 1] < solid.box[1, 1])
        )
        width = float((solid.box[1] - solid.box[0]).max())
        near = near[
            np.all(
                flat[near] @ solid.outline[:, :2].T + solid.outline[:, 2]
                < -CONVEX_TOLERANCE * width,
                axis=1,
            )
        ]
        near = near[
            np.all(
                vertices[near] @ solid.normals.T
                < solid.offsets - CONVEX_TOLERANCE * solid.extent,
                axis=1,
            )
        ]
        if len(near) < 3:
            continue
        behind = np.zeros(len(vertices), dtype=bool)
        behind[near] = True
        hidden |= behind[triangles].all(axis=1)
    return hidden


__all__ = ["ConvexSolid", "convex_solid", "shadowed_triangles", "view_plane"]
