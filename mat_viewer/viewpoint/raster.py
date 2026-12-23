"""Edge-aware visibility score of one view of a :class:`DrawnScene`.

All terms are dimensionless and come from one vectorised orthographic
depth buffer built from the drawn primitives; nothing is rebuilt per view.

``hA``
    Hidden fraction of atom-disc area. Occluders are atoms and bonds; an
    atom hidden only by its own bonds is not occluded (a property of the
    ball-and-stick style, not of the view).
``hE``
    Hidden fraction of cell-edge length. An edge sample is hidden when an
    atom or bond is in front of it, or when another edge is in front of it
    inside a halo of twice the drawn line width (two lines that close read
    as one). An edge that projects shorter than twice its drawn width reads
    as a dot and counts as hidden.
``cE``
    Fraction of atom-disc area that is visible but has a cell-edge line in
    front of it.
``fill``
    ``min(w / (h * aspect), h * aspect / w)`` of the projected drawn
    content (atoms, bonds, cell box): 1 means the content matches the
    frame's aspect ratio.

``S = hA + W_EDGE * hE + W_COV * cE + W_FILL * (1 - fill)``; lower is
better. The score is evaluated on a fixed reference canvas so the choice of
a view is a function of the scene only, never of the export size.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from ..render.isosurface_framing import DEFAULT_FRAMING_MARGIN
from .drawn import DrawnScene, screen_basis

# Reference canvas the score is evaluated on (pixels, at scale 1).
REFERENCE_CANVAS_WIDTH = 420
REFERENCE_CANVAS_HEIGHT = 360
REFERENCE_SCALE = 1.0
FRAMING_MARGIN = DEFAULT_FRAMING_MARGIN

# Score weights.
W_EDGE = 0.5
W_COVER = 1.0
W_FILL = 0.25

# Two cell edges closer than HALO_WIDTHS line widths read as one line.
HALO_WIDTHS = 2.0
# Depth tolerance (angstrom): equal-depth edges (shared vertex) hide neither.
DEPTH_EPS = 1.0e-6
# Raster resolution: a pixel is a quarter of the smallest drawn feature,
# but the long side of the grid never exceeds this many pixels.
RASTER_FEATURE_FRACTION = 0.25
RASTER_MAX_SIDE = 640
# Smallest half-height of a fitted frame, angstrom.
MIN_HALF_HEIGHT = 0.5
# Pixels per chunk when stamping primitives (bounds peak memory).
_CHUNK_PIXELS = 3_000_000


@dataclass(frozen=True)
class ViewScore:
    """Score terms of one view plus the frame fitted to it."""

    h_atom: float
    h_edge: float
    c_edge: float
    fill: float
    base: float
    half_height: float
    center_xy: tuple[float, float]

    def terms(self) -> dict[str, float]:
        return {
            "hA": self.h_atom,
            "hE": self.h_edge,
            "cE": self.c_edge,
            "fill": self.fill,
        }


def combine_terms(h_atom: float, h_edge: float, c_edge: float, fill: float) -> float:
    return float(h_atom + W_EDGE * h_edge + W_COVER * c_edge + W_FILL * (1.0 - fill))


def content_fill(width: float, height: float, aspect: float) -> float:
    if width <= 0.0 or height <= 0.0:
        return 0.0
    return float(min(width / (height * aspect), height * aspect / width))


def fit_frame(
    drawn: DrawnScene,
    right: np.ndarray,
    up: np.ndarray,
    *,
    aspect: float,
    margin: float = FRAMING_MARGIN,
) -> tuple[float, tuple[float, float], float]:
    """Projected-content fit: ``(half_height, (cx, cy), fill)``.

    The frame is centred on, and sized from, the projection of everything
    drawn (atom spheres with their radii, bond and fade cylinders, cell
    box), not from the corners of the world bounding box.
    """
    x0, x1, y0, y1 = drawn.support(right, up)
    width, height = x1 - x0, y1 - y0
    half = max(height / 2.0, width / (2.0 * aspect), MIN_HALF_HEIGHT) * margin
    return half, (0.5 * (x0 + x1), 0.5 * (y0 + y1)), content_fill(width, height, aspect)


def estimated_raster_work(drawn: DrawnScene) -> float:
    """Rough pixel count of one scored view (view independent upper bound).

    Each sphere and capsule stamps its screen box. The box area is bounded by
    the squared length of the primitive and the grid pitch comes from the
    smallest feature and the content extent, exactly as in ``score_view``.
    Content with very long primitives next to very small features (a handful
    of atoms in a cell much smaller than the atoms, with thousands of fade
    stubs) costs seconds per candidate and a lot of memory; it is far from the
    ordinary range (about 3e6 for a 1000-atom rock-salt block, 1.6e7 for that
    degenerate case).
    """
    n_atoms = drawn.n_atoms
    n_bonds = len(drawn.bond_radius)
    if not n_atoms and not n_bonds:
        return 0.0
    points = [drawn.centers] if n_atoms else []
    if n_bonds:
        points += [drawn.bond_start, drawn.bond_end]
    extent = float(np.linalg.norm(np.ptp(np.vstack(points), axis=0)))
    features = [drawn.radii.min()] if n_atoms else []
    if n_bonds:
        features.append(drawn.bond_radius.min())
    pitch = max(min(features) * RASTER_FEATURE_FRACTION, extent / RASTER_MAX_SIDE, 1e-9)
    area = float(np.sum((2.0 * drawn.radii) ** 2)) if n_atoms else 0.0
    if n_bonds:
        length = np.linalg.norm(drawn.bond_end - drawn.bond_start, axis=1) + 2.0 * drawn.bond_radius
        area += float(np.sum(length**2))
    return area / pitch**2


def _expand_boxes(ia, ja, width, height):
    """Flat ``(owner, gx, gy)`` for every pixel of every box, chunk by chunk."""
    counts = width * height
    order = np.cumsum(counts)
    begin = 0
    n = len(counts)
    while begin < n:
        base = order[begin - 1] if begin else 0
        end = int(np.searchsorted(order, base + _CHUNK_PIXELS, side="right"))
        end = min(max(end, begin + 1), n)
        sel = slice(begin, end)
        c = counts[sel]
        owner = np.repeat(np.arange(begin, end), c)
        start = np.cumsum(c) - c
        local = np.arange(int(c.sum())) - np.repeat(start, c)
        wr = width[owner]
        yield owner, ia[owner] + local % wr, ja[owner] + local // wr
        begin = end


class _Grid:
    def __init__(self, x0, y0, px, nx, ny):
        self.x0, self.y0, self.px, self.nx, self.ny = x0, y0, px, int(nx), int(ny)

    def cell(self, x, y):
        return (
            np.clip(np.floor((x - self.x0) / self.px).astype(np.int64), 0, self.nx - 1),
            np.clip(np.floor((y - self.y0) / self.px).astype(np.int64), 0, self.ny - 1),
        )

    def centre(self, gx, gy):
        return self.x0 + (gx + 0.5) * self.px, self.y0 + (gy + 0.5) * self.px


def _box(grid, lo_x, hi_x, lo_y, hi_y):
    ia, ja = grid.cell(lo_x, lo_y)
    ib, jb = grid.cell(hi_x, hi_y)
    return ia, ja, ib - ia + 1, jb - ja + 1


def _stamp_max(z_buf, id_buf, index, z, owner):
    """Per-pixel maximum depth and the owner of that maximum."""
    np.maximum.at(z_buf, index, z)
    top = z >= z_buf[index]
    id_buf[index[top]] = owner[top]


def score_view(
    drawn: DrawnScene,
    direction,
    up,
    *,
    width: int = REFERENCE_CANVAS_WIDTH,
    height: int = REFERENCE_CANVAS_HEIGHT,
    scale: float = REFERENCE_SCALE,
    margin: float = FRAMING_MARGIN,
) -> ViewScore:
    """Score one view (``direction`` scene-to-camera, ``up`` screen-up)."""
    right, screen_up, view = screen_basis(direction, up)
    aspect = float(width) / float(height)
    half, (cx, cy), fill = fit_frame(drawn, right, screen_up, aspect=aspect, margin=margin)
    pixels_per_angstrom = (height * scale / 2.0) / half
    line_half = 0.5 * drawn.cell_width_px * scale / pixels_per_angstrom

    centers = drawn.centers
    n_atoms = drawn.n_atoms
    ax, ay, az = centers @ right, centers @ screen_up, centers @ view
    radii = drawn.radii
    bs, be = drawn.bond_start, drawn.bond_end
    bx0, by0, bz0 = bs @ right, bs @ screen_up, bs @ view
    bx1, by1, bz1 = be @ right, be @ screen_up, be @ view
    br = drawn.bond_radius
    edges = drawn.cell_edges
    n_edges = len(edges)
    ex0 = edges[:, 0, :] @ right if n_edges else np.empty(0)
    ey0 = edges[:, 0, :] @ screen_up if n_edges else np.empty(0)
    ez0 = edges[:, 0, :] @ view if n_edges else np.empty(0)
    ex1 = edges[:, 1, :] @ right if n_edges else np.empty(0)
    ey1 = edges[:, 1, :] @ screen_up if n_edges else np.empty(0)
    ez1 = edges[:, 1, :] @ view if n_edges else np.empty(0)

    x0, x1, y0, y1 = drawn.support(right, screen_up)
    pad = (HALO_WIDTHS + 1.0) * line_half if n_edges else 0.0
    x0, x1, y0, y1 = x0 - pad, x1 + pad, y0 - pad, y1 + pad
    features = [radii.min()] if n_atoms else []
    if len(br):
        features.append(br.min())
    if n_edges:
        features.append(2.0 * line_half)
    feature = min(features) if features else 1.0
    px = max(feature * RASTER_FEATURE_FRACTION, max(x1 - x0, y1 - y0) / RASTER_MAX_SIDE)
    grid = _Grid(x0 - 2 * px, y0 - 2 * px, px, math.ceil((x1 - x0) / px) + 5, math.ceil((y1 - y0) / px) + 5)
    shape = (grid.ny, grid.nx)
    z_atoms = np.full(shape, -np.inf).ravel()
    id_atoms = np.full(shape, -1, dtype=np.int64).ravel()

    # --- atoms: discs with a spherical depth bulge
    atom_pixels: list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = []
    if n_atoms:
        ia, ja, wb, hb = _box(grid, ax - radii, ax + radii, ay - radii, ay + radii)
        for owner, gx, gy in _expand_boxes(ia, ja, wb, hb):
            X, Y = grid.centre(gx, gy)
            rho2 = (X - ax[owner]) ** 2 + (Y - ay[owner]) ** 2
            inside = rho2 < radii[owner] ** 2
            owner, gx, gy, rho2 = owner[inside], gx[inside], gy[inside], rho2[inside]
            z = az[owner] + np.sqrt(radii[owner] ** 2 - rho2)
            index = gy * grid.nx + gx
            _stamp_max(z_atoms, id_atoms, index, z, owner)
            atom_pixels.append((owner, index, z, gx))

    # --- bonds: capsules with a cylindrical depth bulge; ids start at n_atoms
    if len(br):
        lo_x, hi_x = np.minimum(bx0, bx1) - br, np.maximum(bx0, bx1) + br
        lo_y, hi_y = np.minimum(by0, by1) - br, np.maximum(by0, by1) + br
        ia, ja, wb, hb = _box(grid, lo_x, hi_x, lo_y, hi_y)
        for owner, gx, gy in _expand_boxes(ia, ja, wb, hb):
            X, Y = grid.centre(gx, gy)
            ex, ey = bx1[owner] - bx0[owner], by1[owner] - by0[owner]
            length2 = ex * ex + ey * ey
            safe = np.where(length2 > 1e-18, length2, 1.0)
            t = np.where(
                length2 > 1e-18,
                np.clip(((X - bx0[owner]) * ex + (Y - by0[owner]) * ey) / safe, 0.0, 1.0),
                0.0,
            )
            d2 = (X - bx0[owner] - t * ex) ** 2 + (Y - by0[owner] - t * ey) ** 2
            inside = d2 < br[owner] ** 2
            owner, gx, gy, t, d2 = owner[inside], gx[inside], gy[inside], t[inside], d2[inside]
            z = bz0[owner] + t * (bz1[owner] - bz0[owner]) + np.sqrt(br[owner] ** 2 - d2)
            _stamp_max(z_atoms, id_atoms, gy * grid.nx + gx, z, owner + n_atoms)

    # --- cell edges: flat lines, at the drawn width and at the halo width
    z_edge = np.full(shape, -np.inf).ravel()
    z_halo = np.full(shape, -np.inf).ravel()
    id_halo = np.full(shape, -1, dtype=np.int64).ravel()
    id_edge_unused = np.full(shape, -1, dtype=np.int64).ravel()
    samples = None
    if n_edges:
        step = px / 2.0
        length = np.maximum(
            np.hypot(ex1 - ex0, ey1 - ey0),
            np.linalg.norm(edges[:, 1, :] - edges[:, 0, :], axis=1),
        )
        count = np.maximum(np.ceil(length / step).astype(np.int64), 2)
        edge_of = np.repeat(np.arange(n_edges), count)
        local = np.arange(int(count.sum())) - np.repeat(np.cumsum(count) - count, count)
        frac = (local + 0.5) / count[edge_of]
        sx = ex0[edge_of] + frac * (ex1 - ex0)[edge_of]
        sy = ey0[edge_of] + frac * (ey1 - ey0)[edge_of]
        sz = ez0[edge_of] + frac * (ez1 - ez0)[edge_of]
        samples = (edge_of, sx, sy, sz)
        for half_width, z_buf, id_buf in (
            (line_half, z_edge, id_edge_unused),
            (HALO_WIDTHS * line_half, z_halo, id_halo),
        ):
            reach = int(math.ceil(half_width / px)) + 1
            offsets = np.arange(-reach, reach + 1)
            ox, oy = np.meshgrid(offsets, offsets)
            ox, oy = ox.ravel(), oy.ravel()
            base_x, base_y = grid.cell(sx, sy)
            gx = (base_x[:, None] + ox[None, :]).ravel()
            gy = (base_y[:, None] + oy[None, :]).ravel()
            owner = np.repeat(edge_of, len(ox))
            X, Y = grid.centre(gx, gy)
            inside = (
                (X - np.repeat(sx, len(ox))) ** 2 + (Y - np.repeat(sy, len(ox))) ** 2
                < half_width**2
            ) & (gx >= 0) & (gx < grid.nx) & (gy >= 0) & (gy < grid.ny)
            z = np.repeat(sz, len(ox))
            _stamp_max(z_buf, id_buf, (gy * grid.nx + gx)[inside], z[inside], owner[inside])

    # --- atom visibility and edge cover
    disc = np.zeros(n_atoms, dtype=np.int64)
    visible = np.zeros(n_atoms, dtype=np.int64)
    covered = np.zeros(n_atoms, dtype=np.int64)
    if n_atoms:
        pair = drawn.bond_atoms
        for owner, index, z, _gx in atom_pixels:
            top = id_atoms[index]
            own = top == owner
            if len(br):
                bond = np.clip(top - n_atoms, 0, len(br) - 1)
                incident = (top >= n_atoms) & (
                    (pair[bond, 0] == owner) | (pair[bond, 1] == owner)
                )
                own |= incident
            disc += np.bincount(owner, minlength=n_atoms)
            visible += np.bincount(owner[own], minlength=n_atoms)
            if n_edges:
                front = own & (z_edge[index] > z_atoms[index] + DEPTH_EPS)
                covered += np.bincount(owner[front], minlength=n_atoms)
    total_disc = max(int(disc.sum()), 1)
    h_atom = 1.0 - float(visible.sum()) / total_disc
    c_edge = float(covered.sum()) / total_disc

    # --- edge visibility along the 3-D edges
    h_edge = 0.0
    if samples is not None:
        edge_of, sx, sy, sz = samples
        gi, gj = grid.cell(sx, sy)
        index = gj * grid.nx + gi
        free = (z_atoms[index] <= sz + DEPTH_EPS) & (
            (id_halo[index] == edge_of) | (z_halo[index] <= sz + DEPTH_EPS)
        )
        real = np.linalg.norm(edges[:, 1, :] - edges[:, 0, :], axis=1)
        projected = np.hypot(ex1 - ex0, ey1 - ey0)
        reads_as_line = projected * pixels_per_angstrom >= 2.0 * drawn.cell_width_px * scale
        free_fraction = np.bincount(edge_of, weights=free.astype(float), minlength=n_edges) / np.bincount(
            edge_of, minlength=n_edges
        )
        total = float(real.sum())
        h_edge = 1.0 - float((real * free_fraction * reads_as_line).sum()) / total if total > 0 else 0.0

    return ViewScore(
        h_atom=float(h_atom),
        h_edge=float(h_edge),
        c_edge=float(c_edge),
        fill=float(fill),
        base=combine_terms(h_atom, h_edge, c_edge, fill),
        half_height=float(half),
        center_xy=(float(cx), float(cy)),
    )


__all__ = [
    "DEPTH_EPS",
    "FRAMING_MARGIN",
    "HALO_WIDTHS",
    "REFERENCE_CANVAS_HEIGHT",
    "REFERENCE_CANVAS_WIDTH",
    "REFERENCE_SCALE",
    "ViewScore",
    "W_COVER",
    "W_EDGE",
    "W_FILL",
    "combine_terms",
    "content_fill",
    "fit_frame",
    "score_view",
]
