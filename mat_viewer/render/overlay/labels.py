"""Atom-label overlay: visibility, slot placement, colour and font metrics.

Every backend that draws atom labels asks this module where to draw them, so
the same plan shows the same labels at the same positions everywhere.

* **Visibility** (``label_visibility``): a label is shown iff its atom is
  visible in the final image.
* **Placement**: after the camera and output size are known, each shown
  label's text box is put in one of a small set of slots around its atom's
  projected disc.  A slot is acceptable when the box stays in the frame, does
  not cross a drawn cell edge, overlaps no other label, and hides less than
  ``COVER_LIMIT`` of every other visible atom's disc.  A label without an
  acceptable slot is dropped, never drawn on top of something.
* **Colour**: one text colour per render, contrast-checked against the
  background.

Coordinates are final output pixels (``plan.width`` by the viewport share of
``plan.height``), y downward, before any supersampling.  Label sizes are
annotation units (points at 96 dpi); structural geometry stays in Angstrom.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import lru_cache
from hashlib import sha256
import json
from typing import Any, Iterable, Mapping

import numpy as np

from ..camera import CameraTransform
from ..contracts import CameraSpec, RenderPlan, TextPrimitive, ViewportPlan
from .label_visibility import (
    VISIBLE_DISC_FRACTION,
    pixels_per_unit,
    SceneGeometry,
    collect_scene,
    disc_samples,
    project_atoms,
    visible_fractions,
)

LABEL_KIND = "atom_label"
PLACEMENTS = ("slots", "fixed")
COVER_LIMIT = 0.10
BOND_COVER_LIMIT = 0.10  # label_bond counts placed boxes covered at least this much
BOND_WEIGHT = 8.0  # one of the 32 box samples (0.25) outweighs the whole 0.02*index tie-break
_BOX_GRID = (8, 4)  # sample points across and down a label box
SLOT_GAP_PX = 2.0
BOX_PAD_PX = 1.0
FIXED_OFFSET_PX = (5.0, -5.0)
INSIDE_CONTRAST = 4.5
_MEASURE_SUPERSAMPLE = 4
_DARK_TEXT = (0.05, 0.05, 0.05)
_ZERO_COUNTS = {"label_atom": 0, "label_label": 0, "label_edge": 0, "label_bond": 0}
_DIAGONAL = float(np.sqrt(0.5))

# Preference order.  Outside slots touch the disc; inside slots sit on the
# atom and are only legal when the text colour contrasts with the atom.
_OUTSIDE_SLOTS = ("NE", "E", "SE", "N", "S", "NW", "W", "SW")
_INSIDE_SLOTS = ("C", "NEi", "SEi", "SWi", "NWi")
SLOT_NAMES = _OUTSIDE_SLOTS + _INSIDE_SLOTS
PLOTLY_TEXTPOSITION = {
    "NE": "top right", "E": "middle right", "SE": "bottom right",
    "N": "top center", "S": "bottom center", "NW": "top left",
    "W": "middle left", "SW": "bottom left", "C": "middle center",
    "NEi": "top right", "SEi": "bottom right", "SWi": "bottom left",
    "NWi": "top left", "fixed": "top right",
}

__all__ = [
    "COVER_LIMIT", "LABEL_KIND", "LabelDraw", "LabelLayout", "PLACEMENTS",
    "PLOTLY_TEXTPOSITION", "SLOT_NAMES", "VISIBLE_DISC_FRACTION",
    "apply_label_layout", "atom_label_primitive", "atom_label_primitives", "contrast_ratio",
    "draw_shared_labels", "label_draws", "label_font", "label_layout", "label_report",
    "label_text_rgba", "plan_label_layouts", "viewport_canvas",
]


# ----------------------------------------------------------------- colour
def _luminance(rgb: Iterable[float]) -> float:
    linear = [
        c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
        for c in (float(v) for v in tuple(rgb)[:3])
    ]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast_ratio(first: Iterable[float], second: Iterable[float]) -> float:
    """WCAG 2 contrast ratio of two RGB colours with channels in [0, 1]."""

    high, low = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def label_text_rgba(background: Iterable[float]) -> tuple[float, float, float, float]:
    """The one label colour for a background: near-black or white.

    A translucent background is composited over white (the colour a viewer
    shows behind a transparent PNG).  The darker or lighter candidate with the
    larger contrast ratio wins; either way the ratio is at least 4.5.
    """

    channels = [float(c) for c in tuple(background)]
    rgb = channels[:3]
    alpha = channels[3] if len(channels) > 3 else 1.0
    rgb = [alpha * c + (1.0 - alpha) for c in rgb]
    dark_ratio = contrast_ratio(_DARK_TEXT, rgb)
    light_ratio = contrast_ratio((1.0, 1.0, 1.0), rgb)
    colour = _DARK_TEXT if dark_ratio >= light_ratio else (1.0, 1.0, 1.0)
    return (*colour, 1.0)


# ------------------------------------------------------------------- font
@lru_cache(maxsize=1)
def _font_path() -> str | None:
    """The DejaVu Sans file matplotlib ships (same face in every backend)."""

    try:
        import matplotlib
        from pathlib import Path

        path = Path(matplotlib.get_data_path()) / "fonts" / "ttf" / "DejaVuSans.ttf"
        return str(path) if path.is_file() else None
    except Exception:  # pragma: no cover - matplotlib is a core dependency
        return None


@lru_cache(maxsize=64)
def label_font(size_px: int):
    """Pillow font used by the CPU raster and by the layout metrics."""

    from PIL import ImageFont

    path = _font_path()
    for candidate in (path, "DejaVuSans.ttf"):
        if candidate is None:
            continue
        try:
            return ImageFont.truetype(candidate, max(1, int(size_px)))
        except OSError:  # pragma: no cover - platform font fallback
            continue
    return ImageFont.load_default()  # pragma: no cover


def font_px(size_pt: float) -> float:
    """Font size in final output pixels for a size in points (96 dpi)."""

    return float(size_pt) * 96.0 / 72.0


@lru_cache(maxsize=4096)
def text_extent(text: str, size_pt: float) -> tuple[float, float, float, float]:
    """Ink box ``(left, top, right, bottom)`` relative to the ``ls`` origin.

    Measured at four times the final size and scaled back, so the box has
    sub-pixel accuracy independent of the raster supersampling factor.
    """

    font = label_font(int(round(font_px(size_pt) * _MEASURE_SUPERSAMPLE)))
    left, top, right, bottom = font.getbbox(text, anchor="ls")
    k = float(_MEASURE_SUPERSAMPLE)
    return (left / k, top / k, right / k, bottom / k)


# ----------------------------------------------------------------- layout
@dataclass(frozen=True)
class PlacedLabel:
    semantic_id: str
    atom_index: int
    text: str
    slot: str
    anchor: tuple[float, float]
    origin: tuple[float, float]  # left-baseline drawing origin
    box: tuple[float, float, float, float]  # ink box x0, y0, x1, y1


@dataclass(frozen=True)
class LabelLayout:
    """Result of :func:`label_layout`; plain data, no side effects."""

    viewport_id: str
    canvas: tuple[int, int]
    placement: str
    key: str
    placed: tuple[PlacedLabel, ...]
    hidden: tuple[tuple[int, str, str], ...]  # (atom_index, label, reason)
    dropped: tuple[tuple[int, str], ...]  # (atom_index, label)
    collisions: Mapping[str, int]
    collisions_fixed_offset: Mapping[str, int]
    unmodelled_occluders: int = 0
    anchored: bool = True

    @property
    def n_labels(self) -> int:
        return len(self.placed) + len(self.hidden) + len(self.dropped)

    @property
    def n_placed(self) -> int:
        return len(self.placed)

    @property
    def n_hidden(self) -> int:
        return len(self.hidden)

    @property
    def n_dropped(self) -> int:
        return len(self.dropped)

    def cost(self) -> int:
        """Scalar for view search: dropped labels plus remaining collisions."""

        return self.n_dropped + sum(self.collisions.values())


@dataclass(frozen=True)
class LabelDraw:
    """One label a backend must draw, in viewport pixels (unscaled)."""

    primitive: TextPrimitive
    origin: tuple[float, float]
    slot: str
    box: tuple[float, float, float, float]


def viewport_canvas(plan: RenderPlan, viewport: ViewportPlan) -> tuple[int, int]:
    """Final-pixel size of one viewport, as the backends compute it."""

    _, _, w, h = viewport.rect
    return (max(1, int(round(plan.width * w))), max(1, int(round(plan.height * h))))


def atom_label_primitive(
    index: int, label: str, position: Iterable[float], background: Iterable[float]
) -> TextPrimitive:
    """The plan-stage label of one atom; the layout stamps its position later."""

    return TextPrimitive(
        semantic_id=f"label:{index}:{label}",
        position=tuple(position),
        text=label,
        rgba=label_text_rgba(background),
        offset_px=FIXED_OFFSET_PX,
        depth_test=False,
        metadata={"kind": LABEL_KIND, "atom_index": index},
    )


def atom_label_primitives(viewport: ViewportPlan) -> list[TextPrimitive]:
    return [
        p for p in viewport.primitives
        if isinstance(p, TextPrimitive) and p.metadata.get("kind") == LABEL_KIND
    ]


def _slot_boxes(
    ax: float, ay: float, radius: float, w: float, h: float
) -> np.ndarray:
    """Top-left corners ``(len(SLOT_NAMES), 2)`` of the candidate boxes."""

    d = radius + SLOT_GAP_PX
    q = d * _DIAGONAL
    return np.array([
        (ax + q, ay - q - h), (ax + d, ay - h / 2), (ax + q, ay + q),
        (ax - w / 2, ay - d - h), (ax - w / 2, ay + d),
        (ax - q - w, ay - q - h), (ax - d - w, ay - h / 2), (ax - q - w, ay + q),
        (ax - w / 2, ay - h / 2),
        (ax + 3.0, ay - 3.0 - h), (ax + 3.0, ay + 3.0),
        (ax - 3.0 - w, ay + 3.0), (ax - 3.0 - w, ay - 3.0 - h),
    ])


def _cover_fraction(boxes: np.ndarray, centres: np.ndarray, radii: np.ndarray) -> np.ndarray:
    """Fraction of each disc covered by each box: ``(S, K)``.

    ``boxes`` is ``(S, 4)`` as x0, y0, x1, y1; discs are sampled with
    ``N_DISC_SAMPLES`` equal-area points.
    """

    if len(centres) == 0:
        return np.zeros((len(boxes), 0))
    pts = centres[:, None, :] + radii[:, None, None] * disc_samples()[None, :, :]
    px, py = pts[None, :, :, 0], pts[None, :, :, 1]
    inside = (
        (px >= boxes[:, None, None, 0]) & (px <= boxes[:, None, None, 2])
        & (py >= boxes[:, None, None, 1]) & (py <= boxes[:, None, None, 3])
    )
    return inside.mean(axis=2)


def _hits_edges(boxes: np.ndarray, p0: np.ndarray, p1: np.ndarray, half: np.ndarray) -> np.ndarray:
    """Whether each box (inflated by the line half-width) meets any segment."""

    if len(p0) == 0:
        return np.zeros(len(boxes), dtype=bool)
    xmin = boxes[:, None, 0] - half[None, :]
    xmax = boxes[:, None, 2] + half[None, :]
    ymin = boxes[:, None, 1] - half[None, :]
    ymax = boxes[:, None, 3] + half[None, :]
    dx, dy = (p1[:, 0] - p0[:, 0])[None, :], (p1[:, 1] - p0[:, 1])[None, :]
    t0 = np.zeros((len(boxes), len(p0)))
    t1 = np.ones((len(boxes), len(p0)))
    rejected = np.zeros((len(boxes), len(p0)), dtype=bool)
    for p, q in (
        (-dx, p0[None, :, 0] - xmin), (dx, xmax - p0[None, :, 0]),
        (-dy, p0[None, :, 1] - ymin), (dy, ymax - p0[None, :, 1]),
    ):
        parallel = np.abs(p) < 1e-12
        rejected |= parallel & (q < 0.0)
        r = q / np.where(parallel, 1.0, p)
        t0 = np.where(~parallel & (p < 0.0), np.maximum(t0, r), t0)
        t1 = np.where(~parallel & (p > 0.0), np.minimum(t1, r), t1)
    return ((t0 <= t1) & ~rejected).any(axis=1)


def _project_edges(scene: SceneGeometry, transform: CameraTransform):
    starts, ends, half = [], [], []
    for segment, width in zip(scene.edges, scene.edge_width_px):
        clipped = transform.clip_segment_world(segment[0], segment[1])
        if clipped is None:
            continue
        xy = transform.project_camera(np.asarray(clipped)).xy
        starts.append(xy[0])
        ends.append(xy[1])
        half.append(0.5 * width)
    return (
        np.asarray(starts, dtype=float).reshape(-1, 2),
        np.asarray(ends, dtype=float).reshape(-1, 2),
        np.asarray(half, dtype=float),
    )


def _project_bonds(scene: SceneGeometry, transform: CameraTransform, height: int):
    """Screen-space ``(p0, p1, half_width_px)`` of every drawn bond cylinder."""

    if len(scene.drawn_bond_radius) == 0:
        return np.zeros((0, 2)), np.zeros((0, 2)), np.zeros(0)
    s_cam = transform.world_to_camera(scene.drawn_bond_start)
    e_cam = transform.world_to_camera(scene.drawn_bond_end)
    s_proj, e_proj = transform.project_camera(s_cam), transform.project_camera(e_cam)
    usable = np.minimum(s_proj.depth, e_proj.depth) > transform.spec.near
    depth = 0.5 * (s_proj.depth + e_proj.depth)
    half = scene.drawn_bond_radius * pixels_per_unit(transform.spec, height, depth)
    return s_proj.xy[usable], e_proj.xy[usable], half[usable]


def _bond_cover(boxes: np.ndarray, bond_data) -> np.ndarray:
    """Fraction of each box ``(S,4)`` lying on a drawn bond (grid sampled)."""

    p0, p1, half = bond_data
    if len(boxes) == 0 or len(p0) == 0:
        return np.zeros(len(boxes))
    nx, ny = _BOX_GRID
    u, v = np.meshgrid((np.arange(nx) + 0.5) / nx, (np.arange(ny) + 0.5) / ny)
    u, v = u.ravel(), v.ravel()
    out = np.zeros(len(boxes))
    seg_lo, seg_hi = np.minimum(p0, p1) - half[:, None], np.maximum(p0, p1) + half[:, None]
    ab = p1 - p0
    denom = np.maximum(np.einsum("bk,bk->b", ab, ab), 1e-12)
    for start in range(0, len(boxes), 256):
        chunk = boxes[start:start + 256]
        # only (box, bond) pairs whose bounding boxes meet are measured
        meet = (
            (chunk[:, None, 0] <= seg_hi[None, :, 0]) & (chunk[:, None, 2] >= seg_lo[None, :, 0])
            & (chunk[:, None, 1] <= seg_hi[None, :, 1]) & (chunk[:, None, 3] >= seg_lo[None, :, 1])
        )
        si, bi = np.nonzero(meet)
        if len(si) == 0:
            continue
        px = chunk[si, 0, None] + u[None, :] * (chunk[si, 2] - chunk[si, 0])[:, None]
        py = chunk[si, 1, None] + v[None, :] * (chunk[si, 3] - chunk[si, 1])[:, None]
        rx, ry = px - p0[bi, 0, None], py - p0[bi, 1, None]
        t = np.clip((rx * ab[bi, 0, None] + ry * ab[bi, 1, None]) / denom[bi, None], 0.0, 1.0)
        dx, dy = rx - t * ab[bi, 0, None], ry - t * ab[bi, 1, None]
        hit = dx * dx + dy * dy <= (half[bi] ** 2)[:, None]
        first = np.flatnonzero(np.r_[True, si[1:] != si[:-1]])
        covered = np.logical_or.reduceat(hit, first, axis=0)
        out[start + si[first]] = covered.mean(axis=1)
    return out


def _boxes_overlap(a: np.ndarray, b: np.ndarray, pad: float) -> np.ndarray:
    """``a`` ``(S,4)`` against ``b`` ``(M,4)`` -> ``(S, M)`` overlap flags."""

    if len(b) == 0:
        return np.zeros((len(a), 0), dtype=bool)
    return (
        (np.minimum(a[:, None, 2], b[None, :, 2]) - np.maximum(a[:, None, 0], b[None, :, 0]) > -pad + 1e-9)
        & (np.minimum(a[:, None, 3], b[None, :, 3]) - np.maximum(a[:, None, 1], b[None, :, 1]) > -pad + 1e-9)
    )


def _count_collisions(
    boxes: np.ndarray,
    owners: np.ndarray,
    atoms_xy: np.ndarray,
    atoms_radius: np.ndarray,
    atoms_index: np.ndarray,
    edge_data,
    bond_data,
) -> dict[str, int]:
    """Collision counts for a set of label boxes.

    label_atom: pairs (label, other visible atom) whose disc the box hides by
    at least ``COVER_LIMIT``.  label_label: pairs of intersecting boxes.
    label_edge: labels whose box meets a drawn cell-edge segment.
    label_bond: labels whose box is covered at least ``BOND_COVER_LIMIT`` by
    drawn bond cylinders (a soft criterion: it is minimised, never a drop).
    """

    if len(boxes) == 0:
        return dict(_ZERO_COUNTS)
    cover = _cover_fraction(boxes, atoms_xy, atoms_radius)
    cover[owners[:, None] == atoms_index[None, :]] = 0.0
    overlap = _boxes_overlap(boxes, boxes, 0.0)
    p0, p1, half = edge_data
    return {
        "label_atom": int((cover >= COVER_LIMIT).sum()),
        "label_label": int(np.triu(overlap, k=1).sum()),
        "label_edge": int(_hits_edges(boxes, p0, p1, half).sum()),
        "label_bond": int((_bond_cover(boxes, bond_data) >= BOND_COVER_LIMIT).sum()),
    }


def _layout_key(
    viewport: ViewportPlan, camera: CameraSpec, canvas: tuple[int, int], placement: str
) -> str:
    labels = atom_label_primitives(viewport)
    payload = [
        [getattr(camera, name) for name in (
            "position", "target", "up", "projection", "fov_y_deg", "near", "far", "ortho_scale")],
        list(canvas), placement,
        [(p.semantic_id, p.position, p.text, p.size_pt) for p in labels],
        sha256("\n".join(p.semantic_id for p in viewport.primitives).encode()).hexdigest(),
    ]
    return sha256(json.dumps(payload, default=float, sort_keys=True).encode()).hexdigest()[:16]


def _layout(
    viewport: ViewportPlan, camera: CameraSpec, canvas: tuple[int, int], placement: str
) -> LabelLayout:
    if placement not in PLACEMENTS:
        raise ValueError(f"label placement must be one of {PLACEMENTS}; got {placement!r}")
    width, height = canvas
    key = _layout_key(viewport, camera, canvas, placement)
    labels = sorted(
        atom_label_primitives(viewport),
        key=lambda p: (int(p.metadata.get("atom_index", -1)), p.semantic_id),
    )
    scene = collect_scene(viewport)
    empty = dict(_ZERO_COUNTS)
    if scene.n_atoms == 0 or not labels:
        return LabelLayout(
            viewport.semantic_id, canvas, placement, key, (), (), (), empty, empty,
            anchored=False,
        )
    transform = CameraTransform(camera, width, height)
    projected = project_atoms(scene, transform, canvas)
    fraction = visible_fractions(scene, transform, projected, canvas)
    atom_visible = projected.in_canvas & (fraction >= VISIBLE_DISC_FRACTION)
    row_of: dict[int, int] = {}
    for row, atom in enumerate(scene.atom_index):
        row_of.setdefault(int(atom), row)
    edge_data = _project_edges(scene, transform)
    bond_data = _project_bonds(scene, transform, height)
    obstacle_rows = np.nonzero(atom_visible)[0]
    obs_xy = projected.xy[obstacle_rows]
    obs_r = projected.radius_px[obstacle_rows]
    obs_id = scene.atom_index[obstacle_rows]

    anchors = transform.project_world(np.asarray([p.position for p in labels])).xy
    hidden: list[tuple[int, str, str]] = []
    candidates = []  # (label, anchor, row, radius, w, h, l, t)
    for primitive, anchor in zip(labels, anchors):
        atom = int(primitive.metadata.get("atom_index", -1))
        row = row_of.get(atom)
        if row is None:
            ok = 0.0 <= anchor[0] < width and 0.0 <= anchor[1] < height
            reason, radius = "off_canvas", 0.0
        else:
            ok = bool(atom_visible[row])
            reason = "off_canvas" if not projected.in_canvas[row] else "occluded"
            radius = float(projected.radius_px[row])
        if not ok:
            hidden.append((atom, primitive.text, reason))
            continue
        left, top, right, bottom = text_extent(primitive.text, primitive.size_pt)
        candidates.append((primitive, anchor, row, radius, right - left, bottom - top, left, top))

    placed: list[PlacedLabel] = []
    dropped: list[tuple[int, str]] = []
    fixed_boxes, fixed_owners = [], []

    def make_placed(item, slot, x0, y0) -> PlacedLabel:
        primitive, anchor, _row, _rad, w, h, lx, ty = item
        return PlacedLabel(
            primitive.semantic_id, int(primitive.metadata.get("atom_index", -1)),
            primitive.text, slot, (float(anchor[0]), float(anchor[1])),
            (float(x0 - lx), float(y0 - ty)), (float(x0), float(y0), float(x0 + w), float(y0 + h)),
        )

    for item in candidates:
        primitive, anchor, _row, _rad, w, h, lx, ty = item
        x0, y0 = anchor[0] + FIXED_OFFSET_PX[0] + lx, anchor[1] + FIXED_OFFSET_PX[1] + ty
        fixed_boxes.append((x0, y0, x0 + w, y0 + h))
        fixed_owners.append(int(primitive.metadata.get("atom_index", -1)))

    if placement == "fixed":
        for item, (x0, y0, _x1, _y1) in zip(candidates, fixed_boxes):
            placed.append(make_placed(item, "fixed", x0, y0))
    else:
        options = []
        for item in candidates:
            primitive, anchor, row, radius, w, h, _lx, _ty = item
            corners = _slot_boxes(float(anchor[0]), float(anchor[1]), radius, w, h)
            boxes = np.column_stack((corners, corners[:, 0] + w, corners[:, 1] + h))
            ok = (
                (boxes[:, 0] >= 0.0) & (boxes[:, 1] >= 0.0)
                & (boxes[:, 2] <= width) & (boxes[:, 3] <= height)
            )
            reach = radius + SLOT_GAP_PX + w + h
            near = (
                np.linalg.norm(obs_xy - anchor[None, :], axis=1) < reach + obs_r
            ) & (obs_id != int(primitive.metadata.get("atom_index", -1)))
            cover = _cover_fraction(boxes, obs_xy[near], obs_r[near])
            ok &= (cover < COVER_LIMIT).all(axis=1) if cover.shape[1] else True
            ok &= ~_hits_edges(boxes, *edge_data)
            if row is not None:
                contrast = contrast_ratio(primitive.rgba, scene.rgb[row])
                ok[len(_OUTSIDE_SLOTS):] &= contrast >= INSIDE_CONTRAST
            else:
                ok[len(_OUTSIDE_SLOTS):] = False
            cost = (
                (cover.sum(axis=1) if cover.shape[1] else 0.0)
                + BOND_WEIGHT * _bond_cover(boxes, bond_data)
                + 0.02 * np.arange(len(SLOT_NAMES))
            )
            options.append((boxes, ok, cost))
        order = sorted(
            range(len(candidates)),
            key=lambda k: (int(options[k][1].sum()), int(candidates[k][0].metadata.get("atom_index", -1)),
                           candidates[k][0].semantic_id),
        )
        taken = np.zeros((0, 4))
        for k in order:
            item = candidates[k]
            boxes, ok, cost = options[k]
            free = ok & ~_boxes_overlap(boxes, taken, BOX_PAD_PX).any(axis=1)
            if not free.any():
                dropped.append((int(item[0].metadata.get("atom_index", -1)), item[0].text))
                continue
            slot = int(np.argmin(np.where(free, cost, np.inf)))
            x0, y0 = boxes[slot, 0], boxes[slot, 1]
            placed.append(make_placed(item, SLOT_NAMES[slot], x0, y0))
            taken = np.vstack((taken, boxes[slot][None, :]))
        placed.sort(key=lambda p: (p.atom_index, p.semantic_id))
        dropped.sort()

    def counts(boxes_list, owners_list):
        return _count_collisions(
            np.asarray(boxes_list, dtype=float).reshape(-1, 4),
            np.asarray(owners_list, dtype=np.int64), obs_xy, obs_r, obs_id, edge_data, bond_data,
        )

    final = counts([p.box for p in placed], [p.atom_index for p in placed])
    baseline = final if placement == "fixed" else counts(fixed_boxes, fixed_owners)
    return LabelLayout(
        viewport.semantic_id, canvas, placement, key, tuple(placed),
        tuple(sorted(hidden)), tuple(dropped), final, baseline,
        unmodelled_occluders=scene.unmodelled, anchored=True,
    )


def label_layout(
    plan: RenderPlan,
    camera: CameraSpec | None = None,
    canvas: tuple[int, int] | None = None,
    *,
    viewport_id: str | None = None,
    placement: str | None = None,
) -> LabelLayout:
    """Place the atom labels of one viewport; pure and side-effect free.

    ``camera`` and ``canvas`` (final output pixels of the viewport) default to
    the viewport's own camera and size, so a view search can call this with a
    trial camera on an unchanged plan.  Nothing is stamped into the plan.
    """

    viewport = None
    for candidate in plan.viewports:
        if viewport_id is not None and candidate.semantic_id == viewport_id:
            viewport = candidate
            break
        if viewport_id is None and atom_label_primitives(candidate):
            viewport = candidate
            break
    if viewport is None:
        if viewport_id is not None:
            raise KeyError(f"no viewport {viewport_id!r}")
        viewport = plan.viewports[0]
    mode = placement or str(plan.metadata.get("label_placement", "slots"))
    return _layout(
        viewport, camera or viewport.camera, canvas or viewport_canvas(plan, viewport), mode
    )


def plan_label_layouts(plan: RenderPlan, placement: str | None = None) -> dict[str, LabelLayout]:
    """Layout of every viewport that has atom labels and atom geometry."""

    mode = placement or str(plan.metadata.get("label_placement", "slots"))
    out = {}
    for viewport in plan.viewports:
        if atom_label_primitives(viewport):
            layout = _layout(viewport, viewport.camera, viewport_canvas(plan, viewport), mode)
            if layout.anchored:
                out[viewport.semantic_id] = layout
    return out


def label_report(layouts: Mapping[str, LabelLayout]) -> dict[str, Any]:
    """JSON-ready summary of one or more layouts."""

    values = list(layouts.values())
    total = lambda name: sum(getattr(v, name) for v in values)  # noqa: E731
    keys = tuple(_ZERO_COUNTS)
    return {
        "placement": values[0].placement if values else None,
        "requested": total("n_labels"),
        "placed": total("n_placed"),
        "hidden": total("n_hidden"),
        "dropped": total("n_dropped"),
        "hidden_atoms": sorted(a for v in values for a, _t, _r in v.hidden),
        "dropped_atoms": sorted(a for v in values for a, _t in v.dropped),
        "dropped_labels": [t for _a, t in sorted(x for v in values for x in v.dropped)],
        "collisions": {k: sum(v.collisions[k] for v in values) for k in keys},
        "collisions_fixed_offset": {k: sum(v.collisions_fixed_offset[k] for v in values) for k in keys},
        "unmodelled_occluders": sum(v.unmodelled_occluders for v in values),
    }


def _dropped_notice(report: Mapping[str, Any]) -> str:
    atoms = report["dropped_atoms"]
    shown = ", ".join(str(a) for a in atoms[:8]) + (", ..." if len(atoms) > 8 else "")
    return (
        f"{report['dropped']} of {report['requested']} atom labels were dropped because no "
        f"collision-free position exists at this view and size (atoms {shown}); "
        "use --label-placement fixed to draw them anyway"
    )


def apply_label_layout(plan: RenderPlan, placement: str | None = None) -> RenderPlan:
    """Stamp the shared layout into the plan's atom-label primitives.

    Each atom label gets its slot, drawing origin (``label_origin_px``), the
    ``offset_px`` that reproduces it from the projected anchor, and a
    ``label_status`` of ``placed``, ``hidden`` or ``dropped``.  A layout key
    ties the stamp to the camera and canvas it was computed for; backends
    recompute when it no longer matches.  The report goes to
    ``plan.metadata['labels']`` and one notice is appended when labels were
    dropped.
    """

    mode = placement or str(plan.metadata.get("label_placement", "slots"))
    layouts = plan_label_layouts(plan, mode)
    if not layouts:
        return plan
    viewports = []
    for viewport in plan.viewports:
        layout = layouts.get(viewport.semantic_id)
        if layout is None:
            viewports.append(viewport)
            continue
        by_id = {p.semantic_id: p for p in layout.placed}
        status = {}
        for atom, text, reason in layout.hidden:
            status[atom] = ("hidden", reason)
        for atom, _text in layout.dropped:
            status[atom] = ("dropped", "no_free_slot")
        primitives = []
        for primitive in viewport.primitives:
            if not (isinstance(primitive, TextPrimitive) and primitive.metadata.get("kind") == LABEL_KIND):
                primitives.append(primitive)
                continue
            meta = dict(primitive.metadata)
            meta["label_layout_key"] = layout.key
            placed = by_id.get(primitive.semantic_id)
            if placed is not None:
                meta.update(label_status="placed", label_slot=placed.slot,
                            label_origin_px=placed.origin, label_box_px=placed.box)
                primitive = replace(
                    primitive, depth_test=False, metadata=meta,
                    offset_px=(placed.origin[0] - placed.anchor[0], placed.origin[1] - placed.anchor[1]),
                )
            else:
                state, reason = status.get(int(meta.get("atom_index", -1)), ("hidden", "occluded"))
                meta.update(label_status=state, label_reason=reason)
                primitive = replace(primitive, depth_test=False, metadata=meta)
            primitives.append(primitive)
        viewports.append(replace(viewport, primitives=tuple(primitives)))
    report = label_report(layouts)
    warnings = plan.warnings
    if report["dropped"]:
        warnings = (*warnings, _dropped_notice(report))
    metadata = {**dict(plan.metadata), "labels": report, "label_placement": mode}
    return replace(plan, viewports=tuple(viewports), metadata=metadata, warnings=warnings)


def label_draws(plan: RenderPlan, viewport: ViewportPlan) -> list[LabelDraw] | None:
    """Atom labels a backend must draw in ``viewport``.

    Returns ``None`` when the viewport has no atom geometry to anchor the
    labels to (the numba batch path); callers then keep their legacy text
    path.  Stamped layouts are used when their key matches the viewport's
    current camera and canvas; otherwise the layout is recomputed.
    """

    labels = atom_label_primitives(viewport)
    if not labels:
        return []
    mode = str(plan.metadata.get("label_placement", "slots"))
    canvas = viewport_canvas(plan, viewport)
    key = _layout_key(viewport, viewport.camera, canvas, mode)
    if all(p.metadata.get("label_layout_key") == key for p in labels):
        return sorted(
            (
                LabelDraw(p, tuple(p.metadata["label_origin_px"]), p.metadata["label_slot"],
                          tuple(p.metadata["label_box_px"]))
                for p in labels if p.metadata.get("label_status") == "placed"
            ),
            key=lambda d: d.primitive.semantic_id,
        )
    layout = _layout(viewport, viewport.camera, canvas, mode)
    if not layout.anchored:
        return None
    by_id = {p.semantic_id: p for p in labels}
    return sorted(
        (LabelDraw(by_id[p.semantic_id], p.origin, p.slot, p.box) for p in layout.placed),
        key=lambda d: d.primitive.semantic_id,
    )


def draw_shared_labels(axes, draws: list[LabelDraw] | None, *, dpi: float) -> None:
    """Draw shared-layout labels on a matplotlib axes whose units are pixels.

    The font size is chosen so the glyphs match the CPU raster: ``size_pt``
    points at 96 dpi, i.e. ``size_pt * 96 / dpi`` matplotlib points.
    """

    for draw in draws or ():
        axes.text(
            float(draw.origin[0]),
            float(draw.origin[1]),
            draw.primitive.text,
            color=tuple(draw.primitive.rgba),
            fontsize=float(draw.primitive.size_pt) * 96.0 / float(dpi),
            ha="left",
            va="baseline",
            clip_on=True,
            rasterized=False,
            zorder=1.0e6,
        )
