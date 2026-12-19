"""The drawn set a view is judged on, read from a render plan.

A :class:`DrawnScene` holds exactly what the renderer draws for the current
display mode: atom spheres (centre and drawn radius), bond and periodic-fade
cylinders (``_raster_start`` / ``_raster_end`` / ``_raster_radius``), the
unit-cell edge segments, and the points of any other mesh or line. It is built
from the primitives of one prepared plan, so the score follows whatever radii,
bonds, replicas and cell box are currently drawn. It never reads a species.

Orthographic projection only: a view is a direction and an up vector, and the
screen basis is the one :class:`mat_viewer.render.contracts.CameraSpec` uses.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

import numpy as np

from ..render.contracts import LinePrimitive, TriangleMeshPrimitive

CELL_KIND = "unit_cell"
# Used only when a cell line carries no width (every plan primitive does).
FALLBACK_CELL_WIDTH_PX = 2.0


def screen_basis(direction, up) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``(right, screen_up, direction)`` for a scene-to-camera direction."""
    view = np.asarray(direction, dtype=float)
    view = view / np.linalg.norm(view)
    right = np.cross(np.asarray(up, dtype=float), view)
    norm = float(np.linalg.norm(right))
    if norm < 1e-9:
        raise ValueError("up vector is parallel to the view direction")
    right = right / norm
    return right, np.cross(view, right), view


@dataclass(frozen=True)
class DrawnScene:
    """Spheres, cylinders and cell edges of one prepared plan."""

    centers: np.ndarray  # (n, 3) atom sphere centres
    radii: np.ndarray  # (n,) drawn sphere radii
    bond_start: np.ndarray  # (m, 3)
    bond_end: np.ndarray  # (m, 3)
    bond_radius: np.ndarray  # (m,)
    bond_atoms: np.ndarray  # (m, 2) ordinals into ``centers``, -1 if not drawn
    cell_edges: np.ndarray  # (e, 2, 3) cell segments, empty when no box is drawn
    cell_width_px: float = FALLBACK_CELL_WIDTH_PX
    extra_points: np.ndarray = field(default_factory=lambda: np.empty((0, 3)))

    @property
    def n_atoms(self) -> int:
        return int(len(self.centers))

    @property
    def has_cell(self) -> bool:
        return bool(len(self.cell_edges))

    def bounds(self, axes) -> tuple[np.ndarray, np.ndarray]:
        """``(low, high)`` of everything drawn along each unit axis in ``axes``.

        Spheres use centre +- radius, cylinders use their end points with the
        flat-cap half-width ``r * sqrt(1 - cos^2)``, the cell box and every
        other primitive use their points. Axes are rows of a ``(k, 3)`` array.
        """
        axes = np.atleast_2d(np.asarray(axes, dtype=float))
        lows: list[np.ndarray] = []
        highs: list[np.ndarray] = []
        if self.n_atoms:
            c = self.centers @ axes.T
            lows.append((c - self.radii[:, None]).min(axis=0))
            highs.append((c + self.radii[:, None]).max(axis=0))
        if len(self.bond_start):
            ends = np.concatenate([self.bond_start, self.bond_end]) @ axes.T
            axis = self.bond_end - self.bond_start
            length = np.linalg.norm(axis, axis=1)
            safe = np.where(length > 0.0, length, 1.0)[:, None]
            cos = (axis / safe) @ axes.T  # (m, k)
            pad = self.bond_radius[:, None] * np.sqrt(np.clip(1.0 - cos * cos, 0.0, None))
            pad = np.concatenate([pad, pad])
            lows.append((ends - pad).min(axis=0))
            highs.append((ends + pad).max(axis=0))
        for points in (self.cell_edges.reshape(-1, 3), self.extra_points):
            if len(points):
                p = points @ axes.T
                lows.append(p.min(axis=0))
                highs.append(p.max(axis=0))
        if not lows:
            zero = np.zeros(len(axes))
            return zero, zero.copy()
        return np.min(lows, axis=0), np.max(highs, axis=0)

    def support(self, right: np.ndarray, up: np.ndarray) -> tuple[float, float, float, float]:
        """``(x0, x1, y0, y1)`` of everything drawn on the screen axes."""
        low, high = self.bounds(np.stack([right, up]))
        return float(low[0]), float(high[0]), float(low[1]), float(high[1])


def _finite(points: np.ndarray) -> np.ndarray:
    points = np.asarray(points, dtype=float).reshape(-1, 3)
    return points[np.all(np.isfinite(points), axis=1)]


def drawn_from_primitives(primitives: Iterable[Any]) -> DrawnScene:
    """Collect the drawn set from the primitives of one viewport."""
    centers: list[Any] = []
    radii: list[float] = []
    atom_index: dict[int, int] = {}
    bond_start: list[Any] = []
    bond_end: list[Any] = []
    bond_radius: list[float] = []
    bond_atoms: list[tuple[int, ...]] = []
    cell: list[np.ndarray] = []
    cell_width = FALLBACK_CELL_WIDTH_PX
    extra: list[np.ndarray] = []
    for primitive in primitives:
        rgba = getattr(primitive, "rgba", None)
        if rgba is not None and float(rgba[3]) <= 0.0:
            continue
        meta = primitive.metadata or {}
        kind = meta.get("kind")
        if isinstance(primitive, TriangleMeshPrimitive):
            shape = meta.get("_raster_shape")
            if kind == "atom" and shape == "sphere":
                atom_index[int(meta.get("atom_index", len(centers)))] = len(centers)
                centers.append(meta["_raster_center"])
                radii.append(float(meta["_raster_radius"]))
            elif shape == "cylinder":
                bond_start.append(meta["_raster_start"])
                bond_end.append(meta["_raster_end"])
                bond_radius.append(float(meta["_raster_radius"]))
                bond_atoms.append(tuple(int(k) for k in (meta.get("atom_indices") or ())[:2]))
            elif kind == "atom":
                # An atom drawn as an ellipsoid or other shape: its vertices.
                extra.append(_finite(primitive.vertices))
            else:
                extra.append(_finite(primitive.vertices))
        elif isinstance(primitive, LinePrimitive):
            segments = np.asarray(primitive.segments, dtype=float)
            if kind == CELL_KIND:
                cell.append(segments.reshape(-1, 2, 3))
                cell_width = float(primitive.width_px)
            else:
                extra.append(_finite(segments))
    pairs = np.full((len(bond_start), 2), -1, dtype=np.int64)
    for k, atoms in enumerate(bond_atoms):
        for slot, atom in enumerate(atoms):
            pairs[k, slot] = atom_index.get(atom, -1)
    extra_points = np.vstack(extra) if extra else np.empty((0, 3))
    return DrawnScene(
        centers=np.asarray(centers, dtype=float).reshape(-1, 3),
        radii=np.asarray(radii, dtype=float),
        bond_start=np.asarray(bond_start, dtype=float).reshape(-1, 3),
        bond_end=np.asarray(bond_end, dtype=float).reshape(-1, 3),
        bond_radius=np.asarray(bond_radius, dtype=float),
        bond_atoms=pairs,
        cell_edges=np.vstack(cell) if cell else np.empty((0, 2, 3)),
        cell_width_px=cell_width,
        extra_points=extra_points,
    )


def drawn_from_plan(plan: Any, viewport: int = 0) -> DrawnScene:
    """The drawn set of ``plan.viewports[viewport]``."""
    return drawn_from_primitives(plan.viewports[viewport].primitives)


__all__ = [
    "CELL_KIND",
    "DrawnScene",
    "drawn_from_plan",
    "drawn_from_primitives",
    "screen_basis",
]
