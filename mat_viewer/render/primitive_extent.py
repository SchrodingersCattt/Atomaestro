"""World-space extents of drawn render primitives along chosen axes.

The support interval of a primitive along a unit axis ``e`` is the range of
``p · e`` over every world point ``p`` the primitive can cover. Spheres,
capped cylinders and ellipsoids that carry analytic raster metadata use that
metadata, so the interval matches the analytic CPU/GPU paths and also bounds
their inscribed tessellation when a backend draws the mesh instead. Other
meshes use their vertices (the projection of a polyhedron is the projection of
its vertices), lines use their segment endpoints and text uses its world
anchor. Line width, glyph size and pixel offsets are screen quantities and are
not part of a world-space extent; callers add a framing margin for them.

These helpers do no camera fitting themselves. They are the measurement layer
under camera fits such as
``mat_viewer.render.publication_assets.fit_camera_to_primitives``.
"""
from __future__ import annotations

from typing import Any, Iterable

import numpy as np

from .contracts import LinePrimitive, TextPrimitive, TriangleMeshPrimitive


def _unit_axes(axes: Any) -> np.ndarray:
    array = np.asarray(axes, dtype=float).reshape(-1, 3)
    norms = np.linalg.norm(array, axis=1)
    if not np.all(np.isfinite(array)) or np.any(norms <= 0.0):
        raise ValueError("extent axes must be finite non-zero three-vectors")
    return array / norms[:, None]


def _primitive_points(primitive: Any) -> np.ndarray:
    if isinstance(primitive, TriangleMeshPrimitive):
        points = np.asarray(primitive.vertices, dtype=float).reshape(-1, 3)
    elif isinstance(primitive, LinePrimitive):
        points = np.asarray(primitive.segments, dtype=float).reshape(-1, 3)
    elif isinstance(primitive, TextPrimitive):
        points = np.asarray([primitive.position], dtype=float)
    else:
        return np.empty((0, 3), dtype=float)
    return points[np.all(np.isfinite(points), axis=1)]


def primitive_axis_interval(
    primitive: Any,
    axes: Any,
) -> tuple[np.ndarray, np.ndarray] | None:
    """Return ``(lower, upper)`` support values of one primitive per axis.

    ``axes`` is one three-vector or an ``(k, 3)`` array; each row is
    normalised. ``None`` means the primitive covers no finite point.
    """
    unit = _unit_axes(axes)
    metadata = primitive.metadata if isinstance(primitive, TriangleMeshPrimitive) else {}
    shape = metadata.get("_raster_shape")
    if shape == "sphere":
        centre = np.asarray(metadata["_raster_center"], dtype=float) @ unit.T
        radius = float(metadata["_raster_radius"])
        return centre - radius, centre + radius
    if shape == "cylinder":
        ends = np.asarray(
            [metadata["_raster_start"], metadata["_raster_end"]], dtype=float
        )
        along = ends[1] - ends[0]
        length = float(np.linalg.norm(along))
        cosines = unit @ (along / length) if length > 0.0 else np.zeros(len(unit))
        # A flat cap of radius r with normal a projects onto e with half-width
        # r * |e - (e·a) a| = r * sqrt(1 - (e·a)^2).
        pad = float(metadata["_raster_radius"]) * np.sqrt(
            np.clip(1.0 - cosines * cosines, 0.0, None)
        )
        projected = ends @ unit.T
        return projected.min(axis=0) - pad, projected.max(axis=0) + pad
    if shape == "ellipsoid":
        centre = np.asarray(metadata["_raster_center"], dtype=float) @ unit.T
        principal = np.asarray(metadata["_raster_axes"], dtype=float).reshape(3, 3)
        lengths = np.asarray(metadata["_raster_lengths"], dtype=float)
        # Support of c + A diag(L) u over |u| = 1 along e is |diag(L) A^T e|.
        half = np.linalg.norm((unit @ principal) * lengths[None, :], axis=1)
        return centre - half, centre + half
    points = _primitive_points(primitive)
    if not len(points):
        return None
    projected = points @ unit.T
    return projected.min(axis=0), projected.max(axis=0)


def primitives_axis_bounds(
    primitives: Iterable[Any],
    axes: Any,
    *,
    include_transparent: bool = False,
) -> tuple[np.ndarray, np.ndarray] | None:
    """Union of :func:`primitive_axis_interval` over drawn primitives.

    Primitives whose base alpha is zero draw nothing and are skipped unless
    ``include_transparent`` is true. ``None`` means nothing is drawn.
    """
    unit = _unit_axes(axes)
    lower = np.full(len(unit), np.inf)
    upper = np.full(len(unit), -np.inf)
    for primitive in primitives:
        rgba = getattr(primitive, "rgba", None)
        if not include_transparent and rgba is not None and float(rgba[3]) <= 0.0:
            continue
        interval = primitive_axis_interval(primitive, unit)
        if interval is None:
            continue
        low, high = interval
        if not (np.all(np.isfinite(low)) and np.all(np.isfinite(high))):
            continue
        lower = np.minimum(lower, low)
        upper = np.maximum(upper, high)
    if not np.all(np.isfinite(lower)):
        return None
    return lower, upper


__all__ = ["primitive_axis_interval", "primitives_axis_bounds"]
