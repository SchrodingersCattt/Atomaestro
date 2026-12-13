"""Camera-facing principal sections and front-octant hatch curves.

CPU, Matplotlib, GPU overlays, Plotly/HTML, and the flat publication
renderer all sample these polylines. Each backend supplies the semi-axis
lengths of the ellipsoid it actually draws. The 3D probability factor and
the flat figure's 2D probability factor therefore stay with the body; this
module does not choose a probability scale.

``HATCH_SURFACE_SCALE`` places the strokes 0.3% outside that ellipsoid so
they are not coplanar with the surface. It is a visual depth bias, not a
probability radius and not an ADP display cap.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

# Visual depth bias, not a scientific radius. See the module docstring.
HATCH_SURFACE_SCALE = 1.003
_LENGTH_EPSILON = 1e-12
_PLANE_VIEW_EPSILON = 1e-8
_SECTION_PAIRS = ((0, 1), (1, 2), (2, 0))


@dataclass(frozen=True)
class PrincipalHatchCurves:
    """World-space polylines for one atom.

    ``sections`` are the visible principal-section arcs. ``hatch`` is the
    set of surface arcs inside the octant that faces the camera. A section
    counted by ``closed_sections`` is a silhouette (its plane is
    perpendicular to the view) and is a closed loop.
    """

    sections: tuple[np.ndarray, ...]
    hatch: tuple[np.ndarray, ...]
    closed_sections: int

    @property
    def section_segments(self) -> int:
        return _segment_count(self.sections)

    @property
    def hatch_segments(self) -> int:
        return _segment_count(self.hatch)

    def segments(self) -> np.ndarray:
        """Return ``(N, 2, 3)`` segments, sections first, then hatch arcs."""
        pieces = [
            np.stack((poly[:-1], poly[1:]), axis=1)
            for poly in (*self.sections, *self.hatch)
            if len(poly) >= 2
        ]
        if not pieces:
            return np.zeros((0, 2, 3))
        return np.concatenate(pieces, axis=0)


def section_sample_count(arc_samples: int) -> int:
    """Samples on one full principal-section loop before visibility clipping."""
    return max(16, 4 * max(3, int(arc_samples)))


def visible_principal_hatch(
    center,
    lengths,
    axes,
    view_direction,
    *,
    line_count: int = 5,
    arc_samples: int = 18,
) -> PrincipalHatchCurves:
    """Return the camera-facing principal sections and the front-octant hatch.

    ``lengths`` are the semi-axes of the ellipsoid being drawn, already
    scaled by that figure's probability factor. ``axes`` columns are the
    corresponding orthonormal principal directions. ``view_direction``
    points from the atom toward the camera.

    A principal section keeps the arc whose outward normal satisfies
    ``normal · view > 0``. The hidden half is omitted, so a translucent
    ellipsoid cannot reveal it by failing to write depth. When the view
    is perpendicular to the section plane the whole ellipse is the
    silhouette and is returned closed. A zero eigenvalue collapses that
    axis to a finite segment and does not produce NaN.

    Hatch arcs stay inside the single octant facing the camera. Their
    endpoints lie on the principal sections.
    """
    center_array = _vector(center, name="center")
    length_array = _lengths(lengths)
    axis_array = _axes(axes)
    view = _unit(view_direction, name="view_direction")
    surface_lengths = length_array * HATCH_SURFACE_SCALE
    view_local = axis_array.T @ view
    sample_count = section_sample_count(arc_samples)
    sections: list[np.ndarray] = []
    closed = 0
    for first, second in _SECTION_PAIRS:
        curve, is_closed = _visible_section(
            center_array,
            axis_array,
            length_array,
            surface_lengths,
            view_local,
            first,
            second,
            sample_count,
        )
        if curve is None:
            continue
        sections.append(curve)
        closed += int(is_closed)
    hatch = _front_octant_arcs(
        center_array,
        axis_array,
        length_array,
        surface_lengths,
        view,
        line_count=line_count,
        arc_samples=arc_samples,
    )
    return PrincipalHatchCurves(
        sections=tuple(sections),
        hatch=tuple(hatch),
        closed_sections=closed,
    )


def _visible_section(
    center: np.ndarray,
    axes: np.ndarray,
    lengths: np.ndarray,
    surface_lengths: np.ndarray,
    view_local: np.ndarray,
    first: int,
    second: int,
    sample_count: int,
) -> tuple[np.ndarray | None, bool]:
    length_a = float(lengths[first])
    length_b = float(lengths[second])
    if length_a <= _LENGTH_EPSILON and length_b <= _LENGTH_EPSILON:
        return None, False
    coeff_a = length_b * float(view_local[first])
    coeff_b = length_a * float(view_local[second])
    amplitude = math.hypot(coeff_a, coeff_b)
    scale_ref = max(length_a, length_b, 1.0)
    if amplitude <= _PLANE_VIEW_EPSILON * scale_ref:
        if length_a <= _LENGTH_EPSILON or length_b <= _LENGTH_EPSILON:
            return _collapsed_diameter(
                center, axes, surface_lengths, first, second, length_a
            ), False
        angles = np.linspace(0.0, 2.0 * math.pi, sample_count, endpoint=False)
        loop = _section_points(
            center, axes, surface_lengths, first, second, angles
        )
        return np.vstack((loop, loop[:1])), True
    phi = math.atan2(coeff_b, coeff_a)
    half = sample_count // 2
    angles = np.linspace(phi - 0.5 * math.pi, phi + 0.5 * math.pi, half + 1)
    return (
        _section_points(center, axes, surface_lengths, first, second, angles),
        False,
    )


def _collapsed_diameter(
    center: np.ndarray,
    axes: np.ndarray,
    surface_lengths: np.ndarray,
    first: int,
    second: int,
    length_a: float,
) -> np.ndarray | None:
    axis = second if length_a <= _LENGTH_EPSILON else first
    radius = float(surface_lengths[axis])
    if radius <= _LENGTH_EPSILON:
        return None
    direction = axes[:, axis]
    return np.vstack((center + direction * radius, center - direction * radius))


def _section_points(
    center: np.ndarray,
    axes: np.ndarray,
    surface_lengths: np.ndarray,
    first: int,
    second: int,
    angles: np.ndarray,
) -> np.ndarray:
    local = np.zeros((len(angles), 3))
    local[:, first] = np.cos(angles)
    local[:, second] = np.sin(angles)
    return center + (local * surface_lengths) @ axes.T


def _front_octant_arcs(
    center: np.ndarray,
    axes: np.ndarray,
    lengths: np.ndarray,
    surface_lengths: np.ndarray,
    view: np.ndarray,
    *,
    line_count: int,
    arc_samples: int,
) -> list[np.ndarray]:
    signs = _facing_octant(lengths, axes, view)
    samples = max(3, int(arc_samples))
    count = max(1, int(line_count))
    sx, sy, sz = signs
    arcs: list[np.ndarray] = []
    for line_index in range(1, count + 1):
        theta = 0.5 * math.pi * line_index / (count + 1)
        phis = np.linspace(0.0, 0.5 * math.pi, samples)
        local = np.column_stack(
            (
                sx * math.sin(theta) * np.cos(phis),
                sy * math.sin(theta) * np.sin(phis),
                np.full(samples, sz * math.cos(theta)),
            )
        )
        polyline = center + (local * surface_lengths) @ axes.T
        if _has_extent(polyline):
            arcs.append(polyline)
    return arcs


def _facing_octant(
    lengths: np.ndarray,
    axes: np.ndarray,
    view: np.ndarray,
) -> tuple[float, float, float]:
    best = (-1.0, -1.0, -1.0)
    best_dot = -float("inf")
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            for sz in (-1.0, 1.0):
                direction = axes @ (lengths * np.array([sx, sy, sz]))
                dot = float(direction @ view)
                if dot > best_dot:
                    best_dot = dot
                    best = (sx, sy, sz)
    return best


def _has_extent(polyline: np.ndarray) -> bool:
    if len(polyline) < 2:
        return False
    return float(np.max(np.ptp(polyline, axis=0))) > _LENGTH_EPSILON


def _segment_count(polylines: tuple[np.ndarray, ...]) -> int:
    return sum(max(len(poly) - 1, 0) for poly in polylines)


def _vector(value, *, name: str) -> np.ndarray:
    array = np.asarray(value, dtype=float).reshape(-1)
    if array.shape != (3,) or not np.all(np.isfinite(array)):
        raise ValueError(f"{name} must be a finite three-dimensional vector")
    return array


def _lengths(value) -> np.ndarray:
    array = np.asarray(value, dtype=float).reshape(-1)
    if array.shape != (3,) or not np.all(np.isfinite(array)) or np.any(array < 0.0):
        raise ValueError("lengths must be three finite non-negative semi-axes")
    return array


def _axes(value) -> np.ndarray:
    array = np.asarray(value, dtype=float)
    if array.shape != (3, 3) or not np.all(np.isfinite(array)):
        raise ValueError("axes must be a finite 3x3 matrix")
    return array


def _unit(value, *, name: str) -> np.ndarray:
    array = _vector(value, name=name)
    norm = float(np.linalg.norm(array))
    if norm < 1e-12:
        raise ValueError(f"{name} must be non-zero")
    return array / norm
