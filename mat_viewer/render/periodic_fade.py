"""Display-only outward periodic extensions with an along-bond opacity gradient.

When ``fade_periodic_bonds`` is enabled, the bonds and atoms that the scene
already draws (the in-cell core) are left untouched and fully opaque. The only
addition is the periodic continuation of the motif through each cell face: for
every drawn atom, each canonical MolCrysKit bond whose image partner lies
outside the reference cell ``[0, 1]^3`` and is not already drawn becomes a
render-only "outward stub". The stub is opaque where it leaves the drawn core
and fades along the bond toward the outside, ending at
``periodic_bond_opacity`` (default 0, fully transparent).

The same rule applies to 1D chains (stubs beyond the two chain ends) and to 3D
frameworks (stubs leaving every cell face). Nothing here changes MolCrysKit
connectivity, BondRecord semantics, or scene site selection.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    from .contracts import Primitive, RenderSpec

_CELL_TOL = 1e-4
_MATCH_TOL = 1e-3
_GRADIENT_STEPS = 12


@dataclass(frozen=True)
class OutwardStub:
    """One render-only periodic continuation leaving the reference cell."""

    start: tuple[float, float, float]
    end: tuple[float, float, float]
    start_atom_index: int
    partner_source_index: int
    start_color: str
    end_color: str


def periodic_fade_enabled(style: Mapping[str, Any] | None) -> bool:
    if not style:
        return False
    return bool(style.get("fade_periodic_bonds", False))


def periodic_fade_outer_opacity(style: Mapping[str, Any] | None) -> float:
    """Opacity at the outer tip of every outward stub (default 0.0)."""
    raw = (style or {}).get("periodic_bond_opacity", 0.0)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 0.0
    if not np.isfinite(value):
        return 0.0
    return max(0.0, min(1.0, value))


def _fractional(points: np.ndarray, inverse_lattice: np.ndarray) -> np.ndarray:
    return np.asarray(points, dtype=float) @ inverse_lattice


def _outside_cell(fractional: np.ndarray) -> bool:
    return bool(np.any(fractional < -_CELL_TOL) or np.any(fractional > 1.0 + _CELL_TOL))


def outward_periodic_stubs(scene: Mapping[str, Any]) -> list[OutwardStub]:
    """Return the outward periodic continuations that the scene does not draw.

    A candidate is a canonical bond record applied to a drawn atom. It is kept
    when the partner position is outside the reference cell and no drawn bond
    already connects the drawn atom to that position.
    """
    from ..config import element_color

    lattice = scene.get("M")
    records = scene.get("_canonical_bond_records") or []
    sources = scene.get("_canonical_source_atoms") or []
    atoms = scene.get("draw_atoms") or []
    if lattice is None or not records or not atoms:
        return []
    try:
        inverse_lattice = np.linalg.inv(np.asarray(lattice, dtype=float))
    except np.linalg.LinAlgError:
        return []

    drawn_by_atom: dict[int, list[np.ndarray]] = {}
    for bond in scene.get("bonds") or []:
        try:
            i = int(bond.get("i", -1))
            j = int(bond.get("j", -1))
        except (TypeError, ValueError):
            continue
        if "start" not in bond or "end" not in bond:
            continue
        start = np.asarray(bond["start"], dtype=float)
        end = np.asarray(bond["end"], dtype=float)
        drawn_by_atom.setdefault(i, []).append(end)
        drawn_by_atom.setdefault(j, []).append(start)

    replicas: dict[int, list[int]] = {}
    for index, atom in enumerate(atoms):
        source = atom.get("_source_index")
        if source is None:
            continue
        replicas.setdefault(int(source), []).append(index)

    neighbours: dict[int, list[tuple[int, np.ndarray]]] = {}
    for record in records:
        try:
            left = int(record["left"])
            right = int(record["right"])
            vector = np.asarray(record["vector"], dtype=float)
        except (KeyError, TypeError, ValueError):
            continue
        if vector.shape != (3,) or not np.all(np.isfinite(vector)):
            continue
        neighbours.setdefault(left, []).append((right, vector))
        if not (left == right and np.allclose(vector, -vector)):
            neighbours.setdefault(right, []).append((left, -vector))

    stubs: list[OutwardStub] = []
    seen: set[tuple[int, int, int, int]] = set()
    for source, partners in neighbours.items():
        for drawn_index in replicas.get(source, []):
            atom = atoms[drawn_index]
            start = np.asarray(atom.get("cart"), dtype=float)
            if start.shape != (3,):
                continue
            for partner, vector in partners:
                end = start + vector
                if not _outside_cell(_fractional(end, inverse_lattice)):
                    continue
                if any(
                    float(np.linalg.norm(point - end)) < _MATCH_TOL
                    for point in drawn_by_atom.get(drawn_index, [])
                ):
                    continue
                key = (drawn_index,) + tuple(round(v * 1e4) for v in end)
                if key in seen:
                    continue
                seen.add(key)
                partner_elem = "C"
                if 0 <= partner < len(sources):
                    partner_elem = str(sources[partner].get("elem", "C"))
                start_color = str(atom.get("color") or element_color(str(atom.get("elem", "C"))))
                stubs.append(
                    OutwardStub(
                        start=tuple(float(v) for v in start),
                        end=tuple(float(v) for v in end),
                        start_atom_index=int(drawn_index),
                        partner_source_index=int(partner),
                        start_color=start_color,
                        end_color=str(element_color(partner_elem)),
                    )
                )
    return stubs


def gradient_pieces(
    stub: OutwardStub,
    outer_opacity: float,
    *,
    steps: int = _GRADIENT_STEPS,
) -> list[tuple[np.ndarray, np.ndarray, str, float]]:
    """Split a stub into pieces ``(start, end, color, opacity)``.

    The stub is halved at its midpoint for endpoint colouring (core colour on
    the inner half, partner colour on the outer half). Each half is subdivided
    into ``steps`` pieces whose opacity follows the linear ramp from 1 at the
    core end to ``outer_opacity`` at the outer tip, sampled at piece centres.
    """
    start = np.asarray(stub.start, dtype=float)
    end = np.asarray(stub.end, dtype=float)
    steps = max(1, int(steps))
    pieces: list[tuple[np.ndarray, np.ndarray, str, float]] = []
    total = 2 * steps
    for index in range(total):
        t0 = index / total
        t1 = (index + 1) / total
        centre = 0.5 * (t0 + t1)
        opacity = 1.0 + (outer_opacity - 1.0) * centre
        color = stub.start_color if index < steps else stub.end_color
        pieces.append((start + t0 * (end - start), start + t1 * (end - start), color, opacity))
    return pieces


PERIODIC_FADE_RAMP = "_periodic_fade_ramp"


def alpha_ramp_grid(
    ramp: Any,
    bounds: tuple[float, float],
    along_axis: np.ndarray,
) -> np.ndarray:
    """Per-pixel opacity multiplier for a cylinder carrying an alpha ramp.

    ``ramp`` is ``(alpha_at_start, alpha_at_end)`` along the primitive's own
    ``_raster_start`` -> ``_raster_end`` axis. ``bounds`` maps the (possibly
    depth-clipped) rasterized segment back onto that axis, and ``along_axis``
    is the segment parameter in ``[0, 1]`` of each pixel.
    """
    alpha_start, alpha_end = (float(ramp[0]), float(ramp[1]))
    low, high = float(bounds[0]), float(bounds[1])
    position = low + (high - low) * np.asarray(along_axis, dtype=float)
    return np.clip(alpha_start + (alpha_end - alpha_start) * position, 0.0, 1.0)


def plotly_periodic_fade_traces(
    scene: Mapping[str, Any],
    style: Mapping[str, Any],
    *,
    lines: bool = False,
) -> list[dict[str, Any]]:
    """Plotly traces for the outward periodic stubs (stepped gradient).

    Plotly mesh/line traces carry one opacity per trace, so the continuous
    along-bond ramp is approximated by short pieces grouped by opacity.
    """
    if not periodic_fade_enabled(style):
        return []
    stubs = outward_periodic_stubs(scene)
    if not stubs:
        return []
    outer = periodic_fade_outer_opacity(style)
    forced = style.get("force_bond_color")
    groups: dict[tuple[str, str], list[tuple[np.ndarray, np.ndarray]]] = {}
    for stub in stubs:
        for start, end, color, opacity in gradient_pieces(stub, outer):
            if opacity <= 1.0e-3:
                continue
            key = (str(forced) if forced else str(color), f"{opacity:.2f}")
            groups.setdefault(key, []).append((start, end))
    traces: list[dict[str, Any]] = []
    base_radius = max(0.04, float(style.get("bond_radius", 0.15)))
    if lines:
        for (color, opacity_bin), segments in groups.items():
            xs: list[float | None] = []
            ys: list[float | None] = []
            zs: list[float | None] = []
            for start, end in segments:
                xs.extend([float(start[0]), float(end[0]), None])
                ys.extend([float(start[1]), float(end[1]), None])
                zs.extend([float(start[2]), float(end[2]), None])
            traces.append(
                {
                    "type": "scatter3d",
                    "x": xs,
                    "y": ys,
                    "z": zs,
                    "mode": "lines",
                    "line": {"color": color, "width": max(1.5, 2.0 * base_radius * 20.0)},
                    "opacity": float(opacity_bin),
                    "hoverinfo": "skip",
                    "showlegend": False,
                    "meta": {"kind": "periodic_fade_stub"},
                }
            )
        return traces
    from .meshes import _cylinder_mesh_batch

    for (color, opacity_bin), segments in groups.items():
        vertices, triangles = _cylinder_mesh_batch(segments, base_radius, sides=6)
        if len(vertices) == 0:
            continue
        n_verts = len(vertices)
        index_dtype = np.int16 if n_verts < 32768 else np.int32
        traces.append(
            {
                "type": "mesh3d",
                "x": np.ascontiguousarray(vertices[:, 0], dtype=np.float32),
                "y": np.ascontiguousarray(vertices[:, 1], dtype=np.float32),
                "z": np.ascontiguousarray(vertices[:, 2], dtype=np.float32),
                "i": np.ascontiguousarray(triangles[:, 0], dtype=index_dtype),
                "j": np.ascontiguousarray(triangles[:, 1], dtype=index_dtype),
                "k": np.ascontiguousarray(triangles[:, 2], dtype=index_dtype),
                "color": color,
                "opacity": float(opacity_bin),
                "hoverinfo": "skip",
                "showlegend": False,
                "meta": {"kind": "periodic_fade_stub"},
            }
        )
    return traces


def cylinder_fade_scale(
    metadata: Mapping[str, Any],
    camera: np.ndarray,
    clipped: Any,
    parameter: np.ndarray,
    projection: str,
    projected_depth: np.ndarray,
) -> np.ndarray | None:
    """Per-pixel alpha multiplier for a cylinder carrying an alpha ramp.

    Returns ``None`` when the primitive has no ramp, so ordinary bonds keep
    the rasterizer's existing alpha path. ``camera`` holds the two unclipped
    camera-space endpoints, ``clipped`` the depth-clipped endpoints, and
    ``parameter`` the screen-space segment parameter of each pixel.
    """
    ramp = metadata.get(PERIODIC_FADE_RAMP)
    if ramp is None:
        return None
    bounds = (0.0, 1.0)
    original = camera[1] - camera[0]
    denominator = float(original @ original)
    if denominator > 1e-18:
        bounds = tuple(
            float(np.clip((point - camera[0]) @ original / denominator, 0.0, 1.0))
            for point in np.asarray(clipped, dtype=float)
        )
    along_axis = parameter
    if projection == "perspective":
        # Perspective-correct interpolation of the segment parameter.
        weight_first = (1.0 - parameter) / np.maximum(projected_depth[0], 1e-15)
        weight_second = parameter / np.maximum(projected_depth[1], 1e-15)
        along_axis = weight_second / np.maximum(weight_first + weight_second, 1e-15)
    return alpha_ramp_grid(ramp, bounds, along_axis)


def periodic_fade_primitives(
    scene: Mapping[str, Any],
    render_spec: RenderSpec,
    atom_representations: Mapping[int, str],
    default_representation: str,
) -> list[Primitive]:
    """Render-only outward periodic stubs with an along-bond opacity gradient."""
    from .geometry import bond_line_primitives, bond_primitives
    from .representations import bond_stroke_for

    outer = periodic_fade_outer_opacity(
        {"periodic_bond_opacity": render_spec.periodic_bond_opacity}
    )
    result: list[Primitive] = []
    for stub_index, stub in enumerate(outward_periodic_stubs(scene)):
        representation = atom_representations.get(
            stub.start_atom_index, default_representation
        )
        stroke = bond_stroke_for(representation, representation)
        if stroke is None:
            continue
        start = np.asarray(stub.start, dtype=float)
        end = np.asarray(stub.end, dtype=float)
        midpoint = 0.5 * (start + end)
        halves = (
            (start, midpoint, stub.start_color, 1.0, 0.5 * (1.0 + outer)),
            (midpoint, end, stub.end_color, 0.5 * (1.0 + outer), outer),
        )
        same_color = stub.start_color == stub.end_color
        if same_color:
            halves = ((start, end, stub.start_color, 1.0, outer),)
        for half_index, (a, b, color, alpha_a, alpha_b) in enumerate(halves):
            semantic_id = f"periodic_fade:{stub_index}:{half_index}"
            metadata = {
                "kind": "periodic_fade_stub",
                "atom_indices": [stub.start_atom_index],
                PERIODIC_FADE_RAMP: (float(alpha_a), float(alpha_b)),
            }
            if stroke in {"wireframe", "flat_illustration"}:
                # Line raster has no along-segment alpha, so approximate the
                # ramp with stepped pieces.
                pieces = ()
                steps = 8
                for step in range(steps):
                    t0, t1 = step / steps, (step + 1) / steps
                    step_alpha = alpha_a + (alpha_b - alpha_a) * 0.5 * (t0 + t1)
                    if step_alpha <= 1.0e-3:
                        continue
                    pieces = pieces + tuple(
                        bond_line_primitives(
                            f"{semantic_id}:{step}",
                            a + t0 * (b - a),
                            a + t1 * (b - a),
                            max(1.0, render_spec.bond_radius * 8.0),
                            color,
                            alpha=step_alpha,
                            metadata={k: v for k, v in metadata.items() if k != PERIODIC_FADE_RAMP},
                        )
                    )
            else:
                pieces = bond_primitives(
                    semantic_id,
                    a,
                    b,
                    render_spec.bond_radius,
                    color,
                    sides=render_spec.cylinder_sides,
                    metadata=metadata,
                )
            result.extend(pieces)
    return result


def add_periodic_fade_arguments(parser: Any) -> None:
    """Add the display-only outward periodic fade flags to ``mat-vis render``."""
    parser.add_argument(
        "--fade-periodic-bonds",
        dest="fade_periodic_bonds",
        action="store_true",
        default=False,
        help=(
            "Display-only: keep the drawn in-cell core unchanged and add the "
            "outward periodic bond continuations that leave each cell face, "
            "fading along the bond toward the outside (1D chains and 3D "
            "frameworks alike)."
        ),
    )
    parser.add_argument(
        "--periodic-bond-opacity",
        type=float,
        default=0.0,
        metavar="ALPHA",
        help=(
            "Opacity in [0, 1] at the outer tip of each outward periodic "
            "extension when --fade-periodic-bonds is set (default: 0.0, fully "
            "transparent). The core-side end of each extension is opaque."
        ),
    )


def apply_periodic_fade_overrides(args: Any, overrides: dict[str, Any]) -> None:
    """Copy the periodic fade CLI flags into the style overrides mapping."""
    import math
    import sys

    overrides["fade_periodic_bonds"] = bool(args.fade_periodic_bonds)
    value = float(args.periodic_bond_opacity)
    if not math.isfinite(value) or not 0.0 <= value <= 1.0:
        sys.exit("Error: --periodic-bond-opacity must be finite and in [0, 1].")
    overrides["periodic_bond_opacity"] = value
