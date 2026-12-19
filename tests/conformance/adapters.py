"""One adapter per backend: render a case, measure the output.

Every adapter returns a :class:`~tests.conformance.measure.Measurement` in
logical pixels taken from what the backend produced: decoded pixels, SVG
geometry, Plotly trace geometry projected by the independent oracle, GPU
draw packets, or terminal glyph cells. No adapter reads a scale that the
renderer reports about itself.

Each adapter states its tolerance and why. Adapters translate the request
("radius 0.4 A drawn, bond radius 0.1 A, s px/A") into the input
convention of their path; the conversion is named and commented where it
is not the identity.
"""

from __future__ import annotations

from dataclasses import replace
from io import BytesIO
import math
import re
from types import SimpleNamespace
import xml.etree.ElementTree as ET

import numpy as np

from .fixtures import (
    ATOM_A_COLOR,
    ATOM_B_COLOR,
    BOND_COLOR,
    CELL_COLOR,
    PairFixture,
    ScaleCase,
)
from .measure import Measurement, NotMeasurable, ScaleRejected, classify, measure_raster
from .oracle import OracleCamera, silhouette_box

# --- tolerances -----------------------------------------------------------

# A coverage-thresholded edge lands within one pixel of the true silhouette
# on each side, so an extent (two edges) or a separation (two centres, each
# within one pixel) is within two pixels.
RASTER_TOLERANCE_PX = 2.0
# Vector and trace geometry is exact floating point; half a pixel covers
# float32 vertex storage and matplotlib's coordinate formatting.
GEOMETRY_TOLERANCE_PX = 0.5
# Tessellation used by the plan builder for vector and trace adapters.
# A polygon with n sides inscribed in a circle has extent between
# cos(pi/n) and 1 times the diameter, hence a relative tolerance of
# 1 - cos(pi/n) for the coarser of the sphere and cylinder tessellations.
SPHERE_DETAIL = (12, 24)
CYLINDER_SIDES = 12
TESSELLATION_REL = 1.0 - math.cos(math.pi / min(SPHERE_DETAIL[0], CYLINDER_SIDES))
# Nominal terminal cell: 8 logical px wide, 16 high (the controller draws
# rows at half the column density). A glyph stands for a whole cell, so a
# position or extent is only known to one cell; the coarser row height
# bounds that error in either direction.
TERMINAL_COLUMN_PX = 8.0
TERMINAL_ROW_PX = 16.0

# radius.py: every path draws ball-and-stick at BALL_STICK_REFERENCE_SCALE x
# the stored reference radius (above the bond-radius floor). Every adapter
# stores the same reference radius, so the drawn radius is the fixture's.
def reference_radius_for(drawn: float) -> float:
    from mat_viewer.render.radius import BALL_STICK_REFERENCE_SCALE

    return drawn / BALL_STICK_REFERENCE_SCALE
NEAR_A = 0.1
FAR_A = 100.0


# --- shared RenderPlan builder ---------------------------------------------

def plan_scene(fixture: PairFixture) -> dict:
    stored = reference_radius_for(fixture.atom_radius)
    atoms = [
        {"elem": "C", "label": label, "cart": list(site), "atom_radius": stored, "color": color}
        for label, site, color in zip(("A1", "B1"), fixture.sites, (ATOM_A_COLOR, ATOM_B_COLOR))
    ]
    atoms += [
        {"elem": "C", "label": f"X{index}", "cart": list(site), "atom_radius": stored, "color": "#808080"}
        for index, site in enumerate(fixture.extra_sites)
    ]
    return {
        "draw_atoms": atoms,
        "bonds": [{"i": 0, "j": 1, "_render_color": BOND_COLOR}],
        "matrix": fixture.cell_matrix,
    }


def camera_spec(camera: OracleCamera):
    from mat_viewer.render.contracts import CameraSpec

    return CameraSpec(
        position=tuple(float(v) for v in camera.eye),
        target=tuple(float(v) for v in camera.target),
        up=tuple(float(v) for v in camera.up),
        projection=camera.projection,
        fov_y_deg=camera.fov_y_deg,
        near=NEAR_A,
        far=FAR_A,
        # CameraSpec.ortho_scale is the half-height of the view in A.
        ortho_scale=camera.ortho_half_height,
    )


def build_plan(case: ScaleCase, *, frame: tuple[int, int] | None = None):
    from mat_viewer.render.planning import prepare_render

    width, height = frame or case.frame
    camera = case.camera()
    if frame is not None:
        camera = replace(camera, width=width, height=height, px_per_angstrom=case.px_per_angstrom * height / case.frame[1])
    return prepare_render(
        plan_scene(case.fixture),
        camera=camera_spec(camera),
        render={
            "representation": "ball_stick",
            "width": width,
            "height": height,
            "scale": case.export_scale,
            "show_cell": True,
            "cell_color": CELL_COLOR,
            "bond_radius": case.fixture.bond_radius,
            "sphere_detail": SPHERE_DETAIL,
            "cylinder_sides": CYLINDER_SIDES,
            "show_axes": False,
            "show_labels": False,
            # Periodic stubs are boundary geometry (#427 part two), not scale.
            "fade_periodic_bonds": False,
        },
    )


def _decode_png(data: bytes) -> np.ndarray:
    from PIL import Image

    return np.asarray(Image.open(BytesIO(data)).convert("RGB"))


# --- pixel adapters ---------------------------------------------------------

def cpu_raster(case: ScaleCase) -> Measurement:
    from mat_viewer.render.cpu import render

    plan = build_plan(case)
    result = render(plan, format="png")
    image = _decode_png(result.data)
    return measure_raster(
        image,
        sampling=image.shape[1] / case.frame[0],
        abs_tolerance_px=RASTER_TOLERANCE_PX,
        tolerance_reason="coverage threshold: each edge within 1 px",
    )


def matplotlib_png(case: ScaleCase) -> Measurement:
    from mat_viewer.render.matplotlib import render

    plan = build_plan(case)
    image = _decode_png(render(plan).data)
    return measure_raster(
        image,
        sampling=image.shape[1] / case.frame[0],
        abs_tolerance_px=RASTER_TOLERANCE_PX,
        tolerance_reason="coverage threshold: each edge within 1 px; the 0.8 px sphere outline is grey, not atom colour",
    )


def gpu_png(case: ScaleCase) -> Measurement:
    from mat_viewer.render.gpu import render

    plan = build_plan(case)
    image = _decode_png(render(plan).data)
    return measure_raster(
        image,
        sampling=image.shape[1] / case.frame[0],
        abs_tolerance_px=RASTER_TOLERANCE_PX,
        tolerance_reason="coverage threshold: each edge within 1 px",
    )


def cpu_batch(case: ScaleCase) -> Measurement:
    """Array kernel used by trajectory and large-frame rendering."""
    from mat_viewer.config import atom_radius as table_radius
    from mat_viewer.loader.frame_batch import FrameBatch
    from mat_viewer.render.cpu.batch import render_frame_batch

    fixture = case.fixture
    # The kernel has no supersampling or export-scale argument; a 2x export
    # is requested the only way it can be: twice the pixels, same view.
    sampling = case.export_scale
    camera = case.camera()
    camera = replace(
        camera,
        width=camera.width * sampling,
        height=camera.height * sampling,
        px_per_angstrom=camera.px_per_angstrom * sampling,
    )
    sites = list(fixture.sites) + list(fixture.extra_sites)
    colours = [ATOM_A_COLOR, ATOM_B_COLOR] + ["#808080"] * len(fixture.extra_sites)
    frame = FrameBatch(
        positions=np.asarray(sites, dtype=float),
        atomic_numbers=np.full(len(sites), 6),
        atom_ids=None,
        origin=np.zeros(3),
        cell=fixture.cell_matrix,
        pbc=np.array([True, True, True]),
        timestep=0,
        source_index=0,
        atom_colors=np.asarray([[int(c[i:i + 2], 16) for i in (1, 3, 5)] for c in colours], dtype=np.uint8),
    )
    result = render_frame_batch(
        frame,
        camera_spec(camera),
        width=camera.width,
        height=camera.height,
        # Radii come from the element table times atom_scale, by the same rule.
        atom_scale=reference_radius_for(fixture.atom_radius) / table_radius("C"),
        cell_color=(255, 0, 255),
        bonds=SimpleNamespace(pairs=np.array([[0, 1]]), vectors=None),
        bond_radius=fixture.bond_radius,
    )
    return measure_raster(
        result.rgba,
        sampling=sampling,
        abs_tolerance_px=RASTER_TOLERANCE_PX,
        tolerance_reason="coverage threshold: each edge within 1 px",
    )


# --- vector -----------------------------------------------------------------

_SVG = "{http://www.w3.org/2000/svg}"
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?(?:e-?\d+)?")
# render_vector's default dpi: one logical pixel is 72/96 pt.
VECTOR_REFERENCE_DPI = 96


def _style_value(style: str, key: str) -> str | None:
    match = re.search(rf"(?:^|;)\s*{key}\s*:\s*([^;]+)", style or "")
    return match.group(1).strip() if match else None


def _hex_to_rgb(text: str) -> np.ndarray | None:
    if not text or not text.startswith("#") or len(text) != 7:
        return None
    return np.array([int(text[i:i + 2], 16) for i in (1, 3, 5)], dtype=float) / 255.0


def _path_points(d: str) -> np.ndarray:
    values = [float(v) for v in _NUMBER.findall(d or "")]
    if len(values) < 2:
        return np.zeros((0, 2))
    return np.asarray(values[: len(values) // 2 * 2]).reshape(-1, 2)


def svg_geometry(data: bytes) -> dict[str, list[np.ndarray]]:
    """Group SVG path vertices (pt) by colour class of their fill or stroke."""
    root = ET.fromstring(data)
    groups: dict[str, list[np.ndarray]] = {}
    for element in root.iter(f"{_SVG}path"):
        if element.get("transform"):
            raise AssertionError("unexpected transformed SVG path; parser needs an update")
        style = element.get("style", "")
        fill = _hex_to_rgb(_style_value(style, "fill") or "")
        stroke = _hex_to_rgb(_style_value(style, "stroke") or "")
        colour = fill if fill is not None else stroke
        if colour is None:
            continue
        masks = classify(colour[None, None, :])
        label = next((name for name in ("red", "blue", "green", "magenta") if masks[name][0, 0]), None)
        if label is None:
            continue
        key = f"{label}-{'fill' if fill is not None else 'stroke'}"
        groups.setdefault(key, []).append(_path_points(element.get("d")))
    return groups


def _box(chunks: list[np.ndarray]) -> tuple[float, float, float, float]:
    points = np.vstack([chunk for chunk in chunks if len(chunk)])
    lo, hi = points.min(axis=0), points.max(axis=0)
    return 0.5 * (lo[0] + hi[0]), 0.5 * (lo[1] + hi[1]), hi[0] - lo[0], hi[1] - lo[1]


def _cluster_edge(points: np.ndarray) -> float | None:
    """Vertical distance between the upper and lower halves' mean rows."""
    if len(points) < 2:
        return None
    ys = points[:, 1]
    middle = 0.5 * (ys.min() + ys.max())
    top, bottom = ys[ys < middle], ys[ys >= middle]
    if not len(top) or not len(bottom):
        return None
    return float(bottom.mean() - top.mean())


def cpu_vector_svg(case: ScaleCase) -> Measurement:
    from mat_viewer.render.cpu.vector import render_vector

    plan = build_plan(case)
    # Export scale 2 is a 2x dpi. SVG user units are pt, and one plan pixel
    # is 72/dpi pt, so lengths convert back to logical px by dpi/72.
    dpi = VECTOR_REFERENCE_DPI * case.export_scale
    data = render_vector(plan, format="svg", dpi=dpi).data
    groups = svg_geometry(data)
    scale = dpi / 72.0
    first = _box(groups["red-fill"])
    second = _box(groups["blue-fill"])
    bond = _box(groups["green-fill"])
    cell_points = np.vstack(groups.get("magenta-stroke", [np.zeros((0, 2))]))
    edge = _cluster_edge(cell_points)
    return Measurement(
        separation_px=math.hypot(second[0] - first[0], second[1] - first[1]) * scale,
        atom_diameter_px=(first[3] * scale, second[3] * scale),
        bond_width_px=bond[3] * scale,
        cell_edge_px=None if edge is None else edge * scale,
        abs_tolerance_px=GEOMETRY_TOLERANCE_PX,
        rel_tolerance=TESSELLATION_REL,
        tolerance_reason="exact path geometry; polygonal spheres and cylinders",
    )


# --- projected primitives (Plotly, GPU packets) -------------------------------

def _sphere_from_vertices(points: np.ndarray) -> tuple[np.ndarray, float]:
    """Centre and circumradius of a tessellated sphere, in world A.

    A world-space mesh is measured by the sphere it stands for; the oracle
    then projects that sphere. This keeps tessellation coarseness (a level
    of detail choice) out of the scale check.
    """
    centre = 0.5 * (points.min(axis=0) + points.max(axis=0))
    return centre, float(np.max(np.linalg.norm(points - centre, axis=1)))


def _cylinder_radius(points: np.ndarray, start: np.ndarray, end: np.ndarray) -> float:
    axis = (end - start) / np.linalg.norm(end - start)
    offsets = points - start
    radial = offsets - np.outer(offsets @ axis, axis)
    return float(np.max(np.linalg.norm(radial, axis=1)))


def _measure_projected(
    camera: OracleCamera,
    atoms: tuple[np.ndarray, np.ndarray],
    bond_points: np.ndarray | None,
    cell_points: np.ndarray | None,
    *,
    atom_marker_px: tuple[float | None, float | None] = (None, None),
    atom_centres: tuple[np.ndarray | None, np.ndarray | None] = (None, None),
    bond_line_px: float | None = None,
    reason: str,
    notes: tuple[str, ...] = (),
) -> Measurement:
    """Measure world-space geometry through the oracle; markers stay in px."""
    from .oracle import cylinder_width_at, sphere_silhouette

    boxes = []
    centres = []
    for index, points in enumerate(atoms):
        if atom_marker_px[index] is not None:
            centre_world = np.asarray(atom_centres[index], dtype=float).reshape(3)
            centre = camera.project(centre_world)[0]
            boxes.append((centre[0], centre[1], atom_marker_px[index], atom_marker_px[index]))
        else:
            if not len(points):
                raise AssertionError("atom not drawn")
            centre_world, radius = _sphere_from_vertices(points)
            boxes.append(silhouette_box(sphere_silhouette(camera, centre_world, radius)))
        centres.append(centre_world)
    separation = math.hypot(boxes[1][0] - boxes[0][0], boxes[1][1] - boxes[0][1])
    if bond_line_px is not None:
        bond_width = bond_line_px
    elif bond_points is not None and len(bond_points):
        radius = _cylinder_radius(bond_points, centres[0], centres[1])
        bond_width = cylinder_width_at(camera, 0.5 * (centres[0] + centres[1]), centres[1] - centres[0], radius)
    else:
        bond_width = None
    edge = None
    if cell_points is not None and len(cell_points) and camera.projection == "orthographic":
        edge = _cluster_edge(camera.project(cell_points))
    return Measurement(
        separation_px=separation,
        atom_diameter_px=(boxes[0][3], boxes[1][3]),
        bond_width_px=bond_width,
        cell_edge_px=edge,
        abs_tolerance_px=GEOMETRY_TOLERANCE_PX,
        tolerance_reason=reason,
        notes=notes,
    )


def _trace_points(trace) -> np.ndarray:
    xs, ys, zs = trace.x, trace.y, trace.z
    if xs is None:
        return np.zeros((0, 3))
    rows = [(x, y, z) for x, y, z in zip(xs, ys, zs) if x is not None and y is not None and z is not None]
    return np.asarray(rows, dtype=float).reshape(-1, 3)


def _trace_colour_class(trace) -> str | None:
    colour = getattr(trace, "color", None)
    if colour is None and getattr(trace, "line", None) is not None:
        colour = trace.line.color
    if colour is None and getattr(trace, "marker", None) is not None:
        colour = trace.marker.color
    if isinstance(colour, (list, tuple)):
        colour = colour[0] if colour else None
    rgb = _parse_css_colour(colour)
    if rgb is None:
        return None
    masks = classify(rgb[None, None, :])
    return next((name for name in ("red", "blue", "green", "magenta", "grey") if masks[name][0, 0]), None)


def _parse_css_colour(value) -> np.ndarray | None:
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    rgb = _hex_to_rgb(text)
    if rgb is not None:
        return rgb
    match = re.match(r"rgba?\(([^)]*)\)", text)
    if match:
        parts = [float(p) for p in match.group(1).split(",")[:3]]
        return np.asarray(parts) / 255.0
    return None


def _plotly_traces_measure(figure, case: ScaleCase, *, reason: str) -> Measurement:
    camera = case.camera()
    atoms: dict[str, np.ndarray] = {}
    markers: dict[str, float] = {}
    centres: dict[str, np.ndarray] = {}
    bond_points: list[np.ndarray] = []
    bond_line_px: float | None = None
    cell_points: list[np.ndarray] = []
    notes: list[str] = []
    for trace in figure.data:
        meta = trace.meta if isinstance(trace.meta, dict) else {}
        role = meta.get("mv_role") or meta.get("kind") or ""
        if "selection" in str(role) or "highlight" in str(role) or "disorder" in str(role):
            continue
        points = _trace_points(trace)
        colour = _trace_colour_class(trace)
        if trace.type == "mesh3d":
            if colour in ("red", "blue") and "bond" not in str(role):
                atoms[colour] = points
            elif colour == "green" or "bond" in str(role):
                bond_points.append(points)
            elif colour in ("magenta", "grey") or "cell" in str(role):
                cell_points.append(points)
        elif trace.type == "scatter3d":
            mode = trace.mode or ""
            if "markers" in mode and colour in ("red", "blue"):
                size = trace.marker.size
                size = size[0] if isinstance(size, (list, tuple)) else size
                markers[colour] = float(size)
                centres[colour] = points[0]
                notes.append(f"atom {colour}: Scatter3d marker {float(size):.2f} px")
            elif "lines" in mode and ("bond" in str(role) or colour == "green"):
                bond_line_px = float(trace.line.width)
                notes.append(f"bond: Scatter3d line {bond_line_px:.2f} px")
            elif "lines" in mode:
                cell_points.append(points)
    if bond_line_px is not None and bond_points:
        raise AssertionError("bond drawn both as mesh and as screen-space line")
    return _measure_projected(
        camera,
        (atoms.get("red", np.zeros((0, 3))), atoms.get("blue", np.zeros((0, 3)))),
        np.vstack(bond_points) if bond_points else None,
        np.vstack(cell_points) if cell_points else None,
        atom_marker_px=(markers.get("red"), markers.get("blue")),
        atom_centres=(centres.get("red"), centres.get("blue")),
        bond_line_px=bond_line_px,
        reason=reason,
        notes=tuple(notes),
    )


def plotly_plan(case: ScaleCase) -> Measurement:
    from mat_viewer.render.plotly import build_figure

    figure = build_figure(build_plan(case))
    return _plotly_traces_measure(
        figure,
        case,
        reason="trace geometry projected by the oracle; markers and line widths taken as px",
    )


# Legacy Dash trace path (render/figures.py::build_figure). It reads the
# stored reference radius by the same rule as the RenderPlan path.
LEGACY_STYLES = {
    "plotly_legacy_mesh": {"material": "mesh"},
    "plotly_legacy_flat": {"material": "flat"},
    "plotly_legacy_fast": {"material": "mesh", "fast_rendering": True},
}


def legacy_scene(fixture: PairFixture) -> dict:
    colours = (ATOM_A_COLOR, ATOM_B_COLOR)
    atoms = [
        {
            "label": f"C{index + 1}", "elem": "C", "cart": list(site),
            "atom_radius": reference_radius_for(fixture.atom_radius), "color": colours[index], "color_light": colours[index],
            "is_minor": False, "occ": 1.0, "uiso": 0.04, "U": None,
        }
        for index, site in enumerate(fixture.sites)
    ]
    lo = np.array([-1.0, -0.25, -1.0])
    hi = np.array([2.5, 3.25, 2.5])
    return {
        "display_mode": "unit_cell",
        "M": fixture.cell_matrix,
        "viewport": {"x": [lo[0], hi[0]], "y": [lo[1], hi[1]], "z": [lo[2], hi[2]]},
        "view_direction": [0.0, 0.0, 1.0],
        "up": [0.0, 1.0, 0.0],
        "draw_atoms": atoms,
        "bonds": [{
            "i": 0, "j": 1, "start": atoms[0]["cart"], "end": atoms[1]["cart"],
            "color_i": BOND_COLOR, "color_j": BOND_COLOR,
            "is_minor": False, "is_disordered": False, "occ": 1.0,
        }],
    }


def plotly_legacy(variant: str):
    def adapter(case: ScaleCase) -> Measurement:
        from mat_viewer.renderer import build_figure

        style = {
            "style": "ball_stick", "display_mode": "unit_cell", "projection": case.projection,
            "atom_scale": 1.0, "bond_radius": case.fixture.bond_radius, "show_unit_cell": True,
            "axis_key_fig_width": float(case.frame[0]), "axis_key_fig_height": float(case.frame[1]),
            "camera": {
                "eye": {"x": 0.0, "y": 0.0, "z": 1.8}, "center": {"x": 0.0, "y": 0.0, "z": 0.0},
                "up": {"x": 0.0, "y": 1.0, "z": 0.0}, "projection": {"type": case.projection},
            },
            **LEGACY_STYLES[variant],
        }
        figure = build_figure(legacy_scene(case.fixture), style)
        return _plotly_traces_measure(
            figure,
            case,
            reason="trace geometry projected by the oracle; markers and line widths taken as px",
        )

    return adapter


def gpu_packets(case: ScaleCase) -> Measurement:
    """Packet level: what the GPU backend is asked to draw, without a device."""
    from mat_viewer.render.gpu_packets import lower_plan

    lowered = lower_plan(build_plan(case))
    camera = case.camera()
    spheres = [packet for packet in lowered.packets if packet.kind == "sphere"]
    cylinders = [packet for packet in lowered.packets if packet.kind == "cylinder"]
    lines = [packet for packet in lowered.packets if packet.kind == "line"]
    from .oracle import cylinder_width_at, sphere_silhouette

    def colour_of(packet) -> str | None:
        masks = classify(np.asarray(packet.rgba[:3], dtype=float)[None, None, :])
        return next((name for name in ("red", "blue", "green", "magenta") if masks[name][0, 0]), None)

    by_colour = {colour_of(packet): packet for packet in spheres}
    boxes = [
        silhouette_box(sphere_silhouette(camera, by_colour[name].vertices[0], by_colour[name].metadata["radius"]))
        for name in ("red", "blue")
    ]
    widths = []
    for packet in cylinders:
        start, end = np.asarray(packet.vertices[:2], dtype=float)
        # Each bond half is its own cylinder; measure at the shared midpoint
        # of the full bond, which is an end of both halves.
        widths.append(cylinder_width_at(camera, 0.5 * (np.asarray(case.fixture.sites[0]) + case.fixture.sites[1]),
                                        end - start, float(packet.metadata["radius"])))
    cell = [np.asarray(packet.vertices, dtype=float) for packet in lines if colour_of(packet) == "magenta"]
    edge = None
    if cell and camera.projection == "orthographic":
        edge = _cluster_edge(camera.project(np.vstack(cell)))
    return Measurement(
        separation_px=math.hypot(boxes[1][0] - boxes[0][0], boxes[1][1] - boxes[0][1]),
        atom_diameter_px=(boxes[0][3], boxes[1][3]),
        bond_width_px=max(widths) if widths else None,
        cell_edge_px=edge,
        abs_tolerance_px=GEOMETRY_TOLERANCE_PX,
        tolerance_reason="analytic packets projected by the oracle; float32 storage",
    )


# --- terminal ---------------------------------------------------------------

def terminal(case: ScaleCase) -> Measurement:
    """Terminal viewer at ``columns_per_angstrom = s / TERMINAL_COLUMN_PX``.

    The fixture is permuted into the terminal camera's frame (azimuth 0,
    elevation 0 puts world +Y to screen right and +Z up): fixture x -> Y,
    y -> Z, z -> X.
    """
    from mat_viewer.math.camera import Camera
    from mat_viewer.tui.controller import TerminalViewController
    from mat_viewer.tui.crystal_ir import AtomIR, BondIR, CrystalIR, Lattice

    if case.projection != "orthographic":
        raise NotMeasurable("the terminal viewer is orthographic only")
    fixture = case.fixture

    def permute(point) -> np.ndarray:
        x, y, z = point
        return np.array([z, x, y], dtype=float)

    length = fixture.cell_length
    atoms = [
        AtomIR(element, permute(site), permute(site) / length, label=element, index=index,
               atom_id=f"site:{index}", display_copy_id=f"copy:{index}")
        for index, (element, site) in enumerate(zip("CO", fixture.sites))
    ]
    crystal = CrystalIR(
        lattice=Lattice(length, length, length, 90, 90, 90, np.eye(3) * length),
        atoms=atoms,
        bonds=[BondIR(0, 1, fixture.separation)],
    )
    sampling = case.export_scale
    width_cells = max(8, int(round(case.frame[0] * sampling / TERMINAL_COLUMN_PX)))
    height_cells = max(4, int(round(case.frame[1] * sampling / TERMINAL_ROW_PX)))
    camera = Camera(azimuth=case.yaw_deg, elevation=0.0, distance=10.0, target=permute(fixture.target))
    columns_per_angstrom = case.px_per_angstrom * sampling / TERMINAL_COLUMN_PX
    try:
        controller = TerminalViewController(
            crystal, camera=camera, columns_per_angstrom=columns_per_angstrom,
            width=width_cells, height=height_cells, show_axes=False, show_depth=False,
            label_mode="element", mono=True, show_bonds=True, show_cell=True,
        )
    except ValueError as exc:
        raise ScaleRejected(f"{columns_per_angstrom:g} columns/A rejected: {exc}") from exc
    lines = controller.observe().frame.splitlines()
    grid = np.array([list(line.ljust(width_cells)) for line in lines])

    def locate(glyph: str) -> tuple[int, int]:
        rows, cols = np.nonzero(grid == glyph)
        if len(rows) != 1:
            raise AssertionError(f"expected one {glyph!r} glyph, found {len(rows)}:\n" + "\n".join(lines))
        return int(rows[0]), int(cols[0])

    (row_a, col_a), (row_b, col_b) = locate("C"), locate("O")

    def horizontal_run(row: int, col: int) -> int:
        glyph = grid[row, col]
        lo = hi = col
        while lo - 1 >= 0 and grid[row, lo - 1] == glyph:
            lo -= 1
        while hi + 1 < grid.shape[1] and grid[row, hi + 1] == glyph:
            hi += 1
        return hi - lo + 1

    # Bond width: the run of the bond's own glyph through the pair's row
    # at the middle column. Only that glyph counts, so a cell edge drawn on
    # the next row is not mistaken for a thicker bond.
    mid_col = (col_a + col_b) // 2
    bond_glyph = grid[row_a, mid_col]
    bond_rows = 0
    if bond_glyph != " ":
        column = grid[:, mid_col] == bond_glyph
        lo = hi = row_a
        while lo - 1 >= 0 and column[lo - 1]:
            lo -= 1
        while hi + 1 < len(column) and column[hi + 1]:
            hi += 1
        bond_rows = hi - lo + 1
    # Cell: rows below the pair whose glyphs span most of the cell width.
    cell_rows = [
        index for index in range(row_a + 1, grid.shape[0])
        if np.count_nonzero(grid[index] != " ") >= 3
    ]
    edge = None
    if len(cell_rows) >= 2:
        edge = (cell_rows[-1] - cell_rows[0]) * TERMINAL_ROW_PX / sampling
    # Atom extent is measured along the row, the finer direction.
    return Measurement(
        separation_px=math.hypot((col_b - col_a) * TERMINAL_COLUMN_PX, (row_b - row_a) * TERMINAL_ROW_PX) / sampling,
        atom_diameter_px=(horizontal_run(row_a, col_a) * TERMINAL_COLUMN_PX / sampling,
                          horizontal_run(row_b, col_b) * TERMINAL_COLUMN_PX / sampling),
        bond_width_px=bond_rows * TERMINAL_ROW_PX / sampling if bond_rows else None,
        cell_edge_px=edge,
        abs_tolerance_px=TERMINAL_ROW_PX / sampling,
        tolerance_reason="cell quantization: one glyph cell (row height bounds both axes)",
        notes=("atom diameter along the row; bond width along the column",),
    )


__all__ = [
    "cpu_batch",
    "cpu_raster",
    "cpu_vector_svg",
    "gpu_packets",
    "gpu_png",
    "matplotlib_png",
    "plotly_legacy",
    "plotly_plan",
    "terminal",
]
