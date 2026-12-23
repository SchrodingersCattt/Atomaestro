"""Measurements taken from rendered output, in logical pixels.

A raster is classified by dominant channel (see ``fixtures`` colours).
Extents are pixel counts of a coverage-thresholded mask; centres are the
midpoints of those extents. The renderer's own reported scale is never
read.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math

import numpy as np

# A pixel is structural when some channel differs from the background by
# more than this fraction of full range. With a white background this
# keeps antialiased edge pixels that are at least about a quarter covered,
# so each blob edge lands within one pixel of the true silhouette.
STRUCTURAL_DIFFERENCE = 0.25
# A structural pixel belongs to a colour class when its dominant channel
# exceeds the others by this much. Shading scales all channels of a pure
# colour together, so even a dark limb (0.2, 0, 0) is still red.
CLASS_EXCESS = 0.05
# Fraction of a cell outline's width a row must fill to count as part of a
# horizontal edge. Two side strokes of a projected 1.5 A cell cover at most
# half of the width even at 4 px/A, where the strokes are 2 px of 8.
STROKE_ROW_FILL = 0.75


@dataclass(frozen=True)
class Measurement:
    """What one backend drew for one case, in logical pixels."""

    separation_px: float | None
    atom_diameter_px: tuple[float, float] | None
    bond_width_px: float | None
    cell_edge_px: float | None
    # Absolute tolerance for one extent or separation, and a relative one
    # for polygonal approximations; set by the adapter with its reason.
    abs_tolerance_px: float
    rel_tolerance: float = 0.0
    tolerance_reason: str = ""
    notes: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict:
        return {
            "separation_px": self.separation_px,
            "atom_diameter_px": list(self.atom_diameter_px) if self.atom_diameter_px else None,
            "bond_width_px": self.bond_width_px,
            "cell_edge_px": self.cell_edge_px,
            "abs_tolerance_px": self.abs_tolerance_px,
            "rel_tolerance": self.rel_tolerance,
            "notes": list(self.notes),
        }


class NotMeasurable(Exception):
    """The adapter cannot produce this quantity without a product hook."""


class ScaleRejected(NotMeasurable):
    """The backend refused the requested scale with an explicit error.

    The contract allows a backend to report a scale it cannot represent;
    the suite still records the combination as not meeting the scale.
    """


def _rgb(image) -> np.ndarray:
    array = np.asarray(image)
    if array.dtype == np.uint8:
        array = array.astype(float) / 255.0
    return np.asarray(array[..., :3], dtype=float)


def classify(image, background=(1.0, 1.0, 1.0)) -> dict[str, np.ndarray]:
    rgb = _rgb(image)
    bg = np.asarray(background, dtype=float)[:3]
    structural = np.max(np.abs(rgb - bg), axis=-1) > STRUCTURAL_DIFFERENCE
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    magenta = structural & (np.minimum(r, b) - g > CLASS_EXCESS) & (np.abs(r - b) < 0.5 * np.minimum(r, b))
    red = structural & ~magenta & (r - np.maximum(g, b) > CLASS_EXCESS)
    blue = structural & ~magenta & (b - np.maximum(r, g) > CLASS_EXCESS)
    green = structural & (g - np.maximum(r, b) > CLASS_EXCESS)
    grey = structural & ~(magenta | red | blue | green)
    return {
        "structural": structural,
        "red": red,
        "blue": blue,
        "green": green,
        "magenta": magenta,
        "grey": grey,
    }


def blob_box(mask: np.ndarray) -> tuple[float, float, float, float]:
    """``(x_centre, y_centre, width, height)`` of one atom blob.

    The y centre is the midpoint of the row extent. The x centre is the
    median over rows of each row's midpoint, so a bond of the same colour
    that leaves the sphere on one side (a minority of rows) does not move it.
    """
    rows = np.nonzero(mask.any(axis=1))[0]
    if rows.size == 0:
        raise AssertionError("blob not drawn")
    midpoints = []
    widths = []
    for row in rows:
        cols = np.nonzero(mask[row])[0]
        midpoints.append(0.5 * (cols[0] + cols[-1] + 1))
        widths.append(cols[-1] - cols[0] + 1)
    height = float(rows[-1] - rows[0] + 1)
    return float(np.median(midpoints)), 0.5 * (rows[0] + rows[-1] + 1), float(max(widths)), height


def run_length_at(column: np.ndarray, row: float) -> float:
    """Length of the contiguous ``True`` run containing ``row`` (or nearest)."""
    hits = np.nonzero(column)[0]
    if hits.size == 0:
        return 0.0
    start = int(hits[np.argmin(np.abs(hits + 0.5 - row))])
    lo = hi = start
    while lo - 1 >= 0 and column[lo - 1]:
        lo -= 1
    while hi + 1 < column.size and column[hi + 1]:
        hi += 1
    return float(hi - lo + 1)


def horizontal_stroke_rows(mask: np.ndarray) -> list[float]:
    """Centre rows of horizontal strokes.

    A row belongs to a horizontal stroke when it is filled over
    ``STROKE_ROW_FILL`` of the mask's width; the side strokes of a cell
    outline fill far less.
    """
    cols = np.nonzero(mask.any(axis=0))[0]
    if cols.size == 0:
        return []
    span = cols[-1] - cols[0] + 1
    counts = mask.sum(axis=1)
    strong = np.nonzero(counts >= STROKE_ROW_FILL * span)[0]
    groups: list[list[int]] = []
    for row in strong:
        if groups and row == groups[-1][-1] + 1:
            groups[-1].append(int(row))
        else:
            groups.append([int(row)])
    return [
        float(np.average(np.asarray(group) + 0.5, weights=counts[group]))
        for group in groups
    ]


def measure_raster(
    image,
    *,
    sampling: float = 1.0,
    abs_tolerance_px: float,
    rel_tolerance: float = 0.0,
    tolerance_reason: str = "",
    bond_mask: str = "structural",
    cell_mask: str | tuple[str, ...] | None = "magenta",
    atom_masks: tuple[str, str] = ("red", "blue"),
    background=(1.0, 1.0, 1.0),
    notes: tuple[str, ...] = (),
) -> Measurement:
    """Measure the canonical pair and cell in a rendered image.

    ``sampling`` is output pixels per logical pixel (device pixel ratio or
    export scale); every length is divided by it.
    """
    masks = classify(image, background)
    first = blob_box(masks[atom_masks[0]])
    second = blob_box(masks[atom_masks[1]])
    separation = math.hypot(second[0] - first[0], second[1] - first[1])
    mid_x = 0.5 * (first[0] + second[0])
    mid_y = 0.5 * (first[1] + second[1])
    bond = masks[bond_mask]
    widths = [
        run_length_at(bond[:, column], mid_y)
        for column in (int(math.floor(mid_x)) + offset for offset in (-1, 0, 1))
        if 0 <= column < bond.shape[1]
    ]
    cell_edge = None
    if cell_mask is not None:
        names = (cell_mask,) if isinstance(cell_mask, str) else cell_mask
        cell = np.logical_or.reduce([masks[name] for name in names])
        rows = horizontal_stroke_rows(cell)
        if len(rows) >= 2:
            cell_edge = rows[-1] - rows[0]
    return Measurement(
        separation_px=separation / sampling,
        atom_diameter_px=(first[3] / sampling, second[3] / sampling),
        bond_width_px=float(np.median(widths)) / sampling if widths else None,
        cell_edge_px=None if cell_edge is None else cell_edge / sampling,
        abs_tolerance_px=abs_tolerance_px,
        rel_tolerance=rel_tolerance,
        tolerance_reason=tolerance_reason,
        notes=notes,
    )
