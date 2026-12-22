"""Synthetic fixtures and camera cases for the physical-scale suite.

Everything is built in code. The canonical pair is the one named in
issue #427: two sites 2 A apart in the image plane, atom radius 0.4 A and
bond radius 0.1 A. At 40 px/A that is 80 px between centres, 32 px atom
diameter and 8 px bond width; at 2x zoom 160, 64 and 16 px.

Layout (A): a cubic cell of edge 1.5 at the origin, and the pair above it
at y = 2.5, centred over the cell in x and z. The camera looks along +z
(rotated about the vertical axis for the ``rotated`` case) at a target
between the two, so the pair and the cell never overlap on screen and
every quantity can be measured on its own.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import math

import numpy as np

from .oracle import OracleCamera

# Colours are chosen so that each structural part has its own dominant
# channel: atom A red, atom B blue, bond green, cell magenta. Shading keeps
# the dominant channel, so classification does not depend on lighting.
ATOM_A_COLOR = "#ff0000"
ATOM_B_COLOR = "#0000ff"
BOND_COLOR = "#00ff00"
CELL_COLOR = "#ff00ff"


@dataclass(frozen=True)
class PairFixture:
    sites: tuple[tuple[float, float, float], tuple[float, float, float]] = (
        (-0.25, 2.5, 0.75),
        (1.75, 2.5, 0.75),
    )
    atom_radius: float = 0.4
    bond_radius: float = 0.1
    cell_length: float = 1.5
    extra_sites: tuple[tuple[float, float, float], ...] = ()

    @property
    def separation(self) -> float:
        return float(np.linalg.norm(np.subtract(self.sites[1], self.sites[0])))

    @property
    def cell_matrix(self) -> np.ndarray:
        return np.eye(3) * self.cell_length

    def cell_vertical_edge(self) -> np.ndarray:
        """The cell edge along +y from the origin, the edge the suite measures."""
        return np.array([[0.0, 0.0, 0.0], [0.0, self.cell_length, 0.0]])

    @property
    def target(self) -> tuple[float, float, float]:
        mid = 0.5 * self.cell_length
        return (mid, 1.5, mid)


CANONICAL = PairFixture()

# Half extents (A) of the region every case must show, measured from the
# target: the pair spans x in [-0.65, 2.15] and y up to 2.9; the cell spans
# y in [0, 1.5]. The 0.25 A margin keeps strokes and antialiasing inside.
FRAME_HALF_WIDTH_A = 1.65
FRAME_HALF_HEIGHT_A = 1.75
# Below this size a frame is padded so that measurements have pixels to
# work with; the scale still comes from the requested px/A, not the size.
MIN_FRAME_PX = 64
PERSPECTIVE_DISTANCE_A = 12.0
ROTATED_YAW_DEG = 40.0


def frame_for(px_per_angstrom: float) -> tuple[int, int]:
    width = max(MIN_FRAME_PX, 2 * math.ceil(FRAME_HALF_WIDTH_A * px_per_angstrom))
    height = max(MIN_FRAME_PX, 2 * math.ceil(FRAME_HALF_HEIGHT_A * px_per_angstrom))
    return width, height


@dataclass(frozen=True)
class ScaleCase:
    """One requested view: a scale, a frame, a camera and a sampling factor."""

    case_id: str
    px_per_angstrom: float
    frame: tuple[int, int]
    projection: str = "orthographic"
    yaw_deg: float = 0.0
    export_scale: int = 1
    # Case whose measurements this one is compared with for zoom ratios.
    zoom_reference: str | None = None
    fixture: PairFixture = field(default=CANONICAL)

    @property
    def view(self) -> tuple[float, float, float]:
        yaw = math.radians(self.yaw_deg)
        return (math.sin(yaw), 0.0, math.cos(yaw))

    def camera(self) -> OracleCamera:
        return OracleCamera(
            target=self.fixture.target,
            view=self.view,
            up=(0.0, 1.0, 0.0),
            px_per_angstrom=self.px_per_angstrom,
            width=self.frame[0],
            height=self.frame[1],
            projection=self.projection,
            distance=PERSPECTIVE_DISTANCE_A,
        )


BASE_SCALE = 40.0
# One frame for the zoom sequence, large enough for its 2x step, as a
# viewer keeps its canvas while the user zooms.
ZOOM_FRAME = frame_for(2.0 * BASE_SCALE)

CASES: tuple[ScaleCase, ...] = (
    ScaleCase("base_40", BASE_SCALE, ZOOM_FRAME),
    ScaleCase("zoom_in_80", 2.0 * BASE_SCALE, ZOOM_FRAME, zoom_reference="base_40"),
    ScaleCase("zoom_out_20", 0.5 * BASE_SCALE, ZOOM_FRAME, zoom_reference="base_40"),
    ScaleCase("reset_40", BASE_SCALE, ZOOM_FRAME, zoom_reference="base_40"),
    ScaleCase("extreme_4", 4.0, frame_for(4.0), zoom_reference="base_40"),
    ScaleCase("extreme_400", 400.0, frame_for(400.0), zoom_reference="base_40"),
    ScaleCase("rotated_40", BASE_SCALE, frame_for(BASE_SCALE), yaw_deg=ROTATED_YAW_DEG),
    ScaleCase("perspective_40", BASE_SCALE, frame_for(BASE_SCALE), projection="perspective"),
    ScaleCase("export2_40", BASE_SCALE, frame_for(BASE_SCALE), export_scale=2),
)
CASES_BY_ID = {case.case_id: case for case in CASES}


def with_scale(case: ScaleCase, px_per_angstrom: float) -> ScaleCase:
    return replace(case, px_per_angstrom=px_per_angstrom)


# Two linked panels: the same pair in a 1.5 A cell, and in a 3 A cell with
# two extra sites, so the panels differ in size and atom count.
PANEL_SMALL = CANONICAL
PANEL_LARGE = PairFixture(
    cell_length=3.0,
    extra_sites=((2.6, 0.4, 0.4), (0.4, 0.4, 2.6)),
)
