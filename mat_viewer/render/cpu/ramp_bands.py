"""Axial opacity bands for vector output of alpha-ramped cylinders.

The CPU raster path fades a cylinder that carries an along-axis alpha ramp
(``PERIODIC_FADE_RAMP`` metadata, see :mod:`mat_viewer.render.periodic_fade`)
per pixel. SVG/PDF fills carry one opacity per path, so the vector painter
splits each ramped triangle into slabs perpendicular to the cylinder axis and
gives every slab the raster ramp value at its centre. The band count matches
the stepped Plotly/RenderPlan approximation of the same ramp.

The functions here are pure geometry: they accept points in any affine frame
(world or camera space) because the axial parameter is affine invariant.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from ..periodic_fade import _GRADIENT_STEPS, PERIODIC_FADE_RAMP, alpha_ramp_grid

# Same piece count as ``periodic_fade.gradient_pieces`` (two halves of
# ``_GRADIENT_STEPS`` pieces), so vector and stepped Plotly output agree.
VECTOR_RAMP_BANDS = 2 * _GRADIENT_STEPS

_AXIS_EPSILON = 1.0e-18
_PARAMETER_EPSILON = 1.0e-9


def axial_parameter(
    points: np.ndarray, axis_start: np.ndarray, axis_end: np.ndarray
) -> np.ndarray:
    """Return ``t`` of each point projected on the ``start -> end`` axis."""
    start = np.asarray(axis_start, dtype=float)
    axis = np.asarray(axis_end, dtype=float) - start
    denominator = float(axis @ axis)
    points = np.asarray(points, dtype=float)
    if denominator <= _AXIS_EPSILON:
        return np.zeros(len(points), dtype=float)
    return (points - start) @ axis / denominator


def _clip_halfspace(
    points: np.ndarray,
    values: np.ndarray,
    threshold: float,
    *,
    keep_greater: bool,
) -> tuple[np.ndarray, np.ndarray]:
    """Sutherland-Hodgman clip of a convex polygon against a linear field."""
    sign = 1.0 if keep_greater else -1.0
    distances = sign * (np.asarray(values, dtype=float) - float(threshold))
    out_points: list[np.ndarray] = []
    out_values: list[float] = []
    count = len(points)
    for index in range(count):
        following = (index + 1) % count
        current_inside = distances[index] >= -_PARAMETER_EPSILON
        following_inside = distances[following] >= -_PARAMETER_EPSILON
        if current_inside:
            out_points.append(points[index])
            out_values.append(float(values[index]))
        if current_inside != following_inside:
            span = distances[index] - distances[following]
            if abs(span) <= _AXIS_EPSILON:
                continue
            weight = distances[index] / span
            out_points.append(points[index] + weight * (points[following] - points[index]))
            out_values.append(
                float(values[index] + weight * (values[following] - values[index]))
            )
    if not out_points:
        return np.empty((0, 3), dtype=float), np.empty(0, dtype=float)
    return np.asarray(out_points, dtype=float), np.asarray(out_values, dtype=float)


def ramp_band_polygons(
    polygon: np.ndarray,
    axis_start: np.ndarray,
    axis_end: np.ndarray,
    ramp: Any,
    *,
    bands: int = VECTOR_RAMP_BANDS,
) -> list[tuple[np.ndarray, float]]:
    """Split a convex polygon into axial bands ``(piece, alpha_scale)``.

    Band ``k`` covers ``t`` in ``[k/bands, (k+1)/bands]``; the first and last
    bands are open toward the cylinder caps. ``alpha_scale`` is the raster
    ramp (:func:`alpha_ramp_grid`) sampled at the band centre and multiplies
    the primitive's own alpha.
    """
    points = np.asarray(polygon, dtype=float)
    if len(points) < 3:
        return []
    bands = max(1, int(bands))
    values = axial_parameter(points, axis_start, axis_end)
    low_t = float(np.min(values))
    high_t = float(np.max(values))
    result: list[tuple[np.ndarray, float]] = []
    for band in range(bands):
        lower = band / bands
        upper = (band + 1) / bands
        first = band == 0
        last = band == bands - 1
        if not first and high_t < lower - _PARAMETER_EPSILON:
            continue
        if not last and low_t > upper + _PARAMETER_EPSILON:
            continue
        piece, piece_values = points, values
        if not first:
            piece, piece_values = _clip_halfspace(
                piece, piece_values, lower, keep_greater=True
            )
        if len(piece) >= 3 and not last:
            piece, piece_values = _clip_halfspace(
                piece, piece_values, upper, keep_greater=False
            )
        if len(piece) < 3:
            continue
        centre = np.asarray([(band + 0.5) / bands], dtype=float)
        scale = float(alpha_ramp_grid(ramp, (0.0, 1.0), centre)[0])
        result.append((piece, scale))
    return result


def primitive_ramp_axis(
    metadata: Any, to_frame: Any
) -> tuple[np.ndarray, np.ndarray, tuple[float, float]] | None:
    """``(axis_start, axis_end, ramp)`` of a ramped cylinder, or ``None``.

    ``to_frame`` maps world points ``(N, 3)`` into the frame the caller's
    polygon vertices live in (e.g. ``CameraTransform.world_to_camera``).
    """
    ramp = (metadata or {}).get(PERIODIC_FADE_RAMP)
    if ramp is None:
        return None
    try:
        endpoints = np.asarray(
            [metadata["_raster_start"], metadata["_raster_end"]], dtype=float
        )
    except (KeyError, TypeError, ValueError):
        return None
    if endpoints.shape != (2, 3):
        return None
    framed = np.asarray(to_frame(endpoints), dtype=float)
    return framed[0], framed[1], (float(ramp[0]), float(ramp[1]))


__all__ = [
    "VECTOR_RAMP_BANDS",
    "axial_parameter",
    "primitive_ramp_axis",
    "ramp_band_polygons",
]
