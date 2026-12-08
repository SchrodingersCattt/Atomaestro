"""Display-only outward periodic extensions with an along-bond opacity gradient.

When ``fade_periodic_bonds`` is enabled, the bonds and atoms that the scene
already draws (the in-cell core) are left untouched and fully opaque. The only
addition is the periodic continuation of the motif through each cell face: for
every *visible* drawn atom, each canonical MolCrysKit bond whose image partner
lies outside the reference cell along a periodic axis and is not already drawn
becomes a render-only "outward stub". The stub is opaque where it leaves the
drawn core and fades along the bond toward the outside, ending at
``periodic_bond_opacity`` (default 0, fully transparent).

Stubs are only meaningful for ``unit_cell`` / ``formula_unit`` displays of
periodic components (connectivity rank >= 1). Rank-0 molecules, cluster /
asymmetric_unit views, and non-periodic axes produce no stubs. Backends that
cannot express an along-bond fade omit the stubs and record a plan warning
instead of drawing opaque fakes.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    from .contracts import Primitive, RenderSpec

_CELL_TOL = 1e-4
_MATCH_TOL = 1e-3
_GRADIENT_STEPS = 12
_ALLOWED_DISPLAY_MODES = frozenset({"unit_cell", "formula_unit"})
PERIODIC_FADE_RAMP = "_periodic_fade_ramp"
PERIODIC_FADE_SOURCE = "_periodic_fade_source"


@dataclass(frozen=True)
class OutwardStub:
    """One render-only periodic continuation leaving the reference cell."""

    start: tuple[float, float, float]
    end: tuple[float, float, float]
    start_atom_index: int
    start_source_index: int
    partner_source_index: int
    start_image: tuple[int, int, int]
    partner_image: tuple[int, int, int]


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


def ramp_alpha(base_alpha: float, tip_opacity: float, t: float) -> float:
    """Resolved opacity along a stub: ``α(t)=α_base*[1-(1-α_tip)*t]``."""
    t = float(np.clip(t, 0.0, 1.0))
    base = max(0.0, min(1.0, float(base_alpha)))
    tip = max(0.0, min(1.0, float(tip_opacity)))
    return base * (1.0 - (1.0 - tip) * t)


def _fractional(points: np.ndarray, inverse_lattice: np.ndarray) -> np.ndarray:
    return np.asarray(points, dtype=float) @ inverse_lattice


def _integer_triplet(value: Any) -> tuple[int, int, int]:
    try:
        values = tuple(int(component) for component in value)
    except (TypeError, ValueError):
        return (0, 0, 0)
    if len(values) != 3:
        return (0, 0, 0)
    return values  # type: ignore[return-value]


def _scene_pbc(scene: Mapping[str, Any]) -> tuple[bool, bool, bool]:
    raw = scene.get("pbc")
    if raw is None:
        # build_bundle_scene scenes omit pbc; a lattice implies the CIF/default
        # all-periodic fallback used elsewhere in the CLI.
        return (True, True, True) if scene.get("M") is not None else (False, False, False)
    try:
        values = tuple(bool(component) for component in raw)
    except TypeError:
        return (False, False, False)
    if len(values) != 3:
        return (False, False, False)
    return values  # type: ignore[return-value]


def _outside_along_pbc(
    fractional: np.ndarray, pbc: tuple[bool, bool, bool]
) -> bool:
    for axis, periodic in enumerate(pbc):
        if not periodic:
            continue
        value = float(fractional[axis])
        if value < -_CELL_TOL or value > 1.0 + _CELL_TOL:
            return True
    return False


def _inside_or_on_cell(
    fractional: np.ndarray, pbc: tuple[bool, bool, bool]
) -> bool:
    """Return whether a point is inside/on the cell along every periodic axis."""
    for axis, periodic in enumerate(pbc):
        if not periodic:
            continue
        value = float(fractional[axis])
        if value < -_CELL_TOL or value > 1.0 + _CELL_TOL:
            return False
    return True


def _fade_contract_allows(scene: Mapping[str, Any]) -> bool:
    mode = str(scene.get("display_mode") or "")
    if mode not in _ALLOWED_DISPLAY_MODES:
        return False
    try:
        rank = int(scene.get("connectivity_rank", 0) or 0)
    except (TypeError, ValueError):
        rank = 0
    if rank < 1:
        return False
    return any(_scene_pbc(scene))


def _visible_atom_indices(
    scene: Mapping[str, Any],
    style: Mapping[str, Any] | None = None,
    *,
    visible_atom_indices: set[int] | None = None,
) -> set[int]:
    if visible_atom_indices is not None:
        return set(visible_atom_indices)
    style = style or {}
    show_hydrogen = bool(style.get("show_hydrogen", True))
    show_minor_only = bool(style.get("show_minor_only", False))
    show_minor = bool(style.get("show_minor", True))
    allowed: set[int] = set()
    atoms = scene.get("draw_atoms") or scene.get("atoms") or []
    for index, atom in enumerate(atoms):
        if not bool(atom.get("_render_visible", atom.get("visible", True))):
            continue
        element = str(atom.get("elem") or atom.get("element") or "").strip().capitalize()
        if not show_hydrogen and element in {"H", "D"}:
            continue
        if show_minor_only and not bool(atom.get("is_minor", False)):
            continue
        if not show_minor and bool(atom.get("is_minor", False)):
            continue
        allowed.add(index)
    return allowed


def _scene_atoms(
    scene: Mapping[str, Any], atoms: Sequence[Mapping[str, Any]] | None = None
) -> Sequence[Mapping[str, Any]]:
    """Drawn atoms, preferring the caller's render-tagged list.

    ``prepare_render`` applies ``atom_groups`` to a local copy of the atom
    list (same order and indices), so stubs must read that list to see
    ``_render_opacity_scale`` / ``_render_radius_scale`` / ``_render_color``.
    """
    if atoms is not None:
        return atoms
    return scene.get("draw_atoms") or scene.get("atoms") or []


def _atom_topology(
    atom: Mapping[str, Any],
) -> tuple[int, tuple[int, int, int]] | None:
    """``(source_site, display_image)`` of a drawn atom, or ``None``."""
    source = atom.get("_source_index")
    if source is None:
        return None
    try:
        return int(source), _integer_triplet(atom.get("_image_shift") or (0, 0, 0))
    except (TypeError, ValueError):
        return None


def outward_periodic_stubs(
    scene: Mapping[str, Any],
    *,
    visible_atom_indices: set[int] | None = None,
    style: Mapping[str, Any] | None = None,
    atoms: Sequence[Mapping[str, Any]] | None = None,
) -> list[OutwardStub]:
    """Return outward periodic continuations that the scene does not draw.

    A candidate starts on a visible drawn atom that lies inside/on the
    reference cell along every periodic axis. The oriented canonical partner
    must fall outside the cell along a periodic axis, and no drawn bond may
    already cover that segment. Dedup uses topological identity
    ``(source, source_image, partner, partner_image)``.
    """
    if not _fade_contract_allows(scene):
        return []
    lattice = scene.get("M")
    records = scene.get("_canonical_bond_records") or []
    atoms = _scene_atoms(scene, atoms)
    if lattice is None or not records or not atoms:
        return []
    try:
        inverse_lattice = np.linalg.inv(np.asarray(lattice, dtype=float))
    except np.linalg.LinAlgError:
        return []
    pbc = _scene_pbc(scene)
    allowed = _visible_atom_indices(
        scene, style, visible_atom_indices=visible_atom_indices
    )
    if not allowed:
        return []

    # "Already drawn" suppression is topological: each drawn bond contributes
    # the directed keys (source_i, image_i, source_j, image_j) of its drawn
    # endpoints, the same key family used for stub dedup. Cartesian endpoint
    # matching is only a fallback for drawn bonds whose endpoints carry no
    # topological identity.
    drawn_topology: set[tuple[int, tuple[int, int, int], int, tuple[int, int, int]]] = set()
    unkeyed_drawn_by_atom: dict[int, list[np.ndarray]] = {}
    for bond in scene.get("bonds") or []:
        try:
            i = int(bond.get("i", -1))
            j = int(bond.get("j", -1))
        except (TypeError, ValueError):
            continue
        if "start" not in bond or "end" not in bond:
            continue
        if 0 <= i < len(atoms) and 0 <= j < len(atoms):
            key_i = _atom_topology(atoms[i])
            key_j = _atom_topology(atoms[j])
            if key_i is not None and key_j is not None:
                drawn_topology.add((*key_i, *key_j))
                drawn_topology.add((*key_j, *key_i))
                continue
        start = np.asarray(bond["start"], dtype=float)
        end = np.asarray(bond["end"], dtype=float)
        unkeyed_drawn_by_atom.setdefault(i, []).append(end)
        unkeyed_drawn_by_atom.setdefault(j, []).append(start)

    replicas: dict[int, list[int]] = {}
    for index, atom in enumerate(atoms):
        if index not in allowed:
            continue
        source = atom.get("_source_index")
        if source is None:
            continue
        replicas.setdefault(int(source), []).append(index)

    neighbours: list[tuple[int, int, tuple[int, int, int], np.ndarray]] = []
    for record in records:
        try:
            left = int(record["left"])
            right = int(record["right"])
            vector = np.asarray(record["vector"], dtype=float)
        except (KeyError, TypeError, ValueError):
            continue
        if vector.shape != (3,) or not np.all(np.isfinite(vector)):
            continue
        delta = _integer_triplet(
            record.get("source_right_image_shift", record.get("right_image_shift"))
        )
        neighbours.append((left, right, delta, vector))
        if not (left == right and np.allclose(vector, 0.0)):
            neighbours.append(
                (right, left, tuple(-component for component in delta), -vector)
            )

    stubs: list[OutwardStub] = []
    seen: set[tuple[int, tuple[int, int, int], int, tuple[int, int, int]]] = set()
    for source, partner, delta, vector in neighbours:
        for drawn_index in replicas.get(source, []):
            atom = atoms[drawn_index]
            start = np.asarray(atom.get("cart"), dtype=float)
            if start.shape != (3,):
                continue
            start_frac = _fractional(start, inverse_lattice)
            # Boundary-replica starts outside the cell must not grow inward or
            # further-out halo stubs; only the in-cell / face core emits.
            if not _inside_or_on_cell(start_frac, pbc):
                continue
            end = start + vector
            end_frac = _fractional(end, inverse_lattice)
            if not _outside_along_pbc(end_frac, pbc):
                continue
            # Displacement must actually leave through a periodic axis.
            delta_frac = end_frac - start_frac
            if not any(
                periodic and abs(float(delta_frac[axis])) > _CELL_TOL
                for axis, periodic in enumerate(pbc)
            ):
                continue
            start_image = _integer_triplet(atom.get("_image_shift") or (0, 0, 0))
            partner_image = tuple(
                start_image[axis] + delta[axis] for axis in range(3)
            )
            key = (source, start_image, partner, partner_image)
            if key in drawn_topology:
                continue
            if any(
                float(np.linalg.norm(point - end)) < _MATCH_TOL
                for point in unkeyed_drawn_by_atom.get(drawn_index, [])
            ):
                continue
            if key in seen:
                continue
            seen.add(key)
            stubs.append(
                OutwardStub(
                    start=tuple(float(v) for v in start),
                    end=tuple(float(v) for v in end),
                    start_atom_index=int(drawn_index),
                    start_source_index=int(source),
                    partner_source_index=int(partner),
                    start_image=start_image,
                    partner_image=partner_image,  # type: ignore[arg-type]
                )
            )
    return stubs


def gradient_pieces(
    stub: OutwardStub,
    outer_opacity: float,
    *,
    steps: int = _GRADIENT_STEPS,
    base_alpha: float = 1.0,
    start_color: str = "#888888",
    end_color: str | None = None,
) -> list[tuple[np.ndarray, np.ndarray, str, float]]:
    """Split a stub into abutting pieces ``(start, end, color, opacity)``.

    Opacity follows ``ramp_alpha`` sampled at piece centres so the sequence is
    monotonic along the full stub axis. Colour may switch at the midpoint.
    """
    start = np.asarray(stub.start, dtype=float)
    end = np.asarray(stub.end, dtype=float)
    steps = max(1, int(steps))
    end_color = start_color if end_color is None else end_color
    pieces: list[tuple[np.ndarray, np.ndarray, str, float]] = []
    total = 2 * steps
    for index in range(total):
        t0 = index / total
        t1 = (index + 1) / total
        centre = 0.5 * (t0 + t1)
        opacity = ramp_alpha(base_alpha, outer_opacity, centre)
        color = start_color if index < steps else end_color
        pieces.append(
            (start + t0 * (end - start), start + t1 * (end - start), color, opacity)
        )
    return pieces


def alpha_ramp_grid(
    ramp: Any,
    bounds: tuple[float, float],
    along_axis: np.ndarray,
) -> np.ndarray:
    """Per-pixel opacity multiplier for a cylinder carrying an alpha ramp."""
    alpha_start, alpha_end = (float(ramp[0]), float(ramp[1]))
    low, high = float(bounds[0]), float(bounds[1])
    position = low + (high - low) * np.asarray(along_axis, dtype=float)
    return np.clip(alpha_start + (alpha_end - alpha_start) * position, 0.0, 1.0)


def cylinder_fade_scale(
    metadata: Mapping[str, Any],
    camera: np.ndarray,
    clipped: Any,
    parameter: np.ndarray,
    projection: str,
    projected_depth: np.ndarray,
) -> np.ndarray | None:
    """Per-pixel alpha multiplier for a cylinder carrying an alpha ramp."""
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
        weight_first = (1.0 - parameter) / np.maximum(projected_depth[0], 1e-15)
        weight_second = parameter / np.maximum(projected_depth[1], 1e-15)
        along_axis = weight_second / np.maximum(weight_first + weight_second, 1e-15)
    return alpha_ramp_grid(ramp, bounds, along_axis)


def _partner_color(
    scene: Mapping[str, Any],
    stub: OutwardStub,
    atom_colors: Mapping[int, Any] | None = None,
    atoms: Sequence[Mapping[str, Any]] | None = None,
) -> Any:
    """Colour of the stub's outer half from the partner's drawn replica.

    Prefers the drawn replica whose display image equals ``partner_image``;
    otherwise any drawn replica of the partner source; finally the partner
    source atom's own colour / element colour.
    """
    from ..config import element_color

    atoms = _scene_atoms(scene, atoms)
    sources = scene.get("_canonical_source_atoms") or []
    fallback = None
    for index, other in enumerate(atoms):
        try:
            if int(other.get("_source_index", -1)) != stub.partner_source_index:
                continue
        except (TypeError, ValueError):
            continue
        if atom_colors is not None and index in atom_colors:
            color = atom_colors[index]
        else:
            color = (
                other.get("_render_color")
                or other.get("_property_color")
                or other.get("color")
            )
        if color is None:
            continue
        if _integer_triplet(other.get("_image_shift") or (0, 0, 0)) == tuple(
            stub.partner_image
        ):
            return color
        if fallback is None:
            fallback = color
    if fallback is not None:
        return fallback
    if 0 <= stub.partner_source_index < len(sources):
        source = sources[stub.partner_source_index]
        return source.get("color") or element_color(str(source.get("elem", "C")))
    return element_color("C")


def _resolve_stub_style(
    scene: Mapping[str, Any],
    stub: OutwardStub,
    render_spec: RenderSpec,
    atom_colors: Mapping[int, Any] | None,
    atoms: Sequence[Mapping[str, Any]] | None = None,
) -> tuple[Any, Any, float, float]:
    """Return ``(start_color, end_color, base_alpha, radius)`` for one stub.

    Stub styling is atom-endpoint based: colours come from the start atom and
    the partner's drawn replica, and base alpha / radius from the start atom's
    occupancy and atom-group scales (the same inputs ordinary bond halves use).
    ``bond_groups`` overrides are intentionally not applied to display-only
    stubs: a stub is not a drawn bond record, so no bond-group rule is matched
    against it.
    """
    from ..config import element_color
    from ..style.disorder import bond_effective_opacity

    atoms = _scene_atoms(scene, atoms)
    atom = atoms[stub.start_atom_index]
    if atom_colors is not None and stub.start_atom_index in atom_colors:
        start_color = atom_colors[stub.start_atom_index]
    else:
        start_color = (
            atom.get("_render_color")
            or atom.get("_property_color")
            or atom.get("color")
            or element_color(str(atom.get("elem", "C")))
        )
    end_color = _partner_color(scene, stub, atom_colors, atoms)
    disorder_style = render_spec.disorder
    base_alpha = bond_effective_opacity(
        {
            "is_minor": bool(atom.get("is_minor", False)),
            "is_disordered": atom.get("is_disordered"),
            "occ": atom.get("occ", atom.get("occupancy")),
            "_render_opacity_scale": atom.get("_render_opacity_scale", 1.0),
            "_render_opacity_group_id": atom.get("_render_opacity_group_id"),
        },
        {
            "disorder": disorder_style,
            "major_opacity": 1.0,
            "minor_opacity": 0.35,
        },
        atom_i=atom,
    )
    radius = float(render_spec.bond_radius) * float(
        atom.get("_render_radius_scale", 1.0) or 1.0
    )
    return start_color, end_color, float(base_alpha), radius


def _draw_mode(render_spec: RenderSpec, stroke: str) -> str:
    backend = str(render_spec.backend)
    if backend in {"gpu", "matplotlib"}:
        return "omit"
    if stroke in {"wireframe", "flat_illustration"}:
        return "stepped_lines"
    if backend == "plotly" or str(render_spec.shading) == "flat":
        return "stepped_cylinders"
    return "ramped_cylinder"


def _stub_trace_meta(is_minor: bool) -> dict[str, Any]:
    """Plotly meta for a stub trace: bond role + start-atom minor flag."""
    from .style.core import _latency_meta

    meta = dict(_latency_meta("bond", is_minor=bool(is_minor)))
    meta["kind"] = "periodic_fade_stub"
    return meta


def plotly_periodic_fade_traces(
    scene: Mapping[str, Any],
    style: Mapping[str, Any],
    *,
    lines: bool = False,
) -> list[dict[str, Any]]:
    """Plotly traces for outward stubs (stepped gradient; legacy build_figure)."""
    if not periodic_fade_enabled(style):
        return []
    stubs = outward_periodic_stubs(scene, style=style)
    if not stubs:
        return []
    outer = periodic_fade_outer_opacity(style)
    forced = style.get("force_bond_color")
    from ..config import element_color
    from ..style.disorder import bond_effective_opacity

    atoms = scene.get("draw_atoms") or scene.get("atoms") or []
    # Group key carries the start atom's minor flag so each trace can be
    # tagged mv_role="bond" + mv_minor and hidden together with major bonds by
    # the runtime show_minor_only restyle (style/core._style_trace_dicts).
    groups: dict[tuple[str, str, bool], list[tuple[np.ndarray, np.ndarray]]] = {}
    for stub in stubs:
        if stub.start_atom_index < 0 or stub.start_atom_index >= len(atoms):
            continue
        atom = atoms[stub.start_atom_index]
        if not bool(atom.get("_render_visible", atom.get("visible", True))):
            continue
        start_color = (
            forced
            or atom.get("_render_color")
            or atom.get("_property_color")
            or atom.get("color")
            or element_color(str(atom.get("elem", "C")))
        )
        end_color = forced or _partner_color(scene, stub)
        is_minor = bool(atom.get("is_minor", False))
        base_alpha = bond_effective_opacity(
            {
                "is_minor": bool(atom.get("is_minor", False)),
                "is_disordered": atom.get("is_disordered"),
                "occ": atom.get("occ", atom.get("occupancy")),
                "_render_opacity_scale": atom.get("_render_opacity_scale", 1.0),
                "_render_opacity_group_id": atom.get("_render_opacity_group_id"),
            },
            style,
            atom_i=atom,
        )
        for start, end, color, opacity in gradient_pieces(
            stub,
            outer,
            base_alpha=base_alpha,
            start_color=str(start_color),
            end_color=str(end_color),
        ):
            if opacity <= 1.0e-3:
                continue
            key = (str(color), f"{opacity:.2f}", is_minor)
            groups.setdefault(key, []).append((start, end))
    traces: list[dict[str, Any]] = []
    base_radius = max(0.04, float(style.get("bond_radius", 0.15)))
    if lines:
        for (color, opacity_bin, is_minor), segments in groups.items():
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
                    "line": {
                        "color": color,
                        "width": max(1.5, 2.0 * base_radius * 20.0),
                    },
                    "opacity": float(opacity_bin),
                    "hoverinfo": "skip",
                    "showlegend": False,
                    "meta": _stub_trace_meta(is_minor),
                }
            )
        return traces
    from .meshes import _cylinder_mesh_batch

    for (color, opacity_bin, is_minor), segments in groups.items():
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
                "meta": _stub_trace_meta(is_minor),
            }
        )
    return traces


def periodic_fade_primitives(
    scene: Mapping[str, Any],
    render_spec: RenderSpec,
    atom_reps: Mapping[int, str],
    default_representation: str,
    *,
    atom_colors: Mapping[int, Any] | None = None,
    atoms: Sequence[Mapping[str, Any]] | None = None,
) -> tuple[list[Primitive], list[str]]:
    """Build render-only outward stubs; return ``(primitives, warnings)``."""
    from .geometry import bond_line_primitives, cylinder_primitive
    from .representations import bond_stroke_for

    warnings: list[str] = []
    visible = set(atom_reps)
    stubs = outward_periodic_stubs(scene, visible_atom_indices=visible, atoms=atoms)
    if not stubs:
        return [], warnings
    outer = periodic_fade_outer_opacity(
        {"periodic_bond_opacity": render_spec.periodic_bond_opacity}
    )
    result: list[Primitive] = []
    omitted = False
    for stub_index, stub in enumerate(stubs):
        # Same visibility set as ordinary bonds: atom_reps only holds starts
        # that survived show_hydrogen / _render_visible filtering.
        if stub.start_atom_index not in atom_reps:
            continue
        representation = atom_reps.get(
            stub.start_atom_index, default_representation
        )
        stroke = bond_stroke_for(representation, representation)
        if stroke is None:
            continue
        mode = _draw_mode(render_spec, stroke)
        if mode == "omit":
            omitted = True
            continue
        start_color, end_color, base_alpha, radius = _resolve_stub_style(
            scene, stub, render_spec, atom_colors, atoms
        )
        style_atoms = _scene_atoms(scene, atoms)
        stub_minor = bool(style_atoms[stub.start_atom_index].get("is_minor", False))
        if base_alpha <= 1.0e-12:
            continue
        start = np.asarray(stub.start, dtype=float)
        end = np.asarray(stub.end, dtype=float)
        source_id = f"periodic_fade:{stub_index}"
        if mode == "ramped_cylinder":
            # One continuous cylinder along the full stub axis: monotonic
            # alpha ramp, no mid-joint compositing bump. Colour uses the
            # resolved core-side style (partner colour is secondary for a
            # fade tip).
            result.append(
                cylinder_primitive(
                    source_id,
                    start,
                    end,
                    radius,
                    start_color,
                    sides=render_spec.cylinder_sides,
                    alpha=1.0,
                    metadata={
                        "kind": "periodic_fade_stub",
                        "mv_role": "bond",
                        "mv_minor": stub_minor,
                        "atom_indices": [stub.start_atom_index],
                        PERIODIC_FADE_SOURCE: source_id,
                        PERIODIC_FADE_RAMP: (
                            float(base_alpha),
                            float(ramp_alpha(base_alpha, outer, 1.0)),
                        ),
                    },
                )
            )
            continue
        pieces = gradient_pieces(
            stub,
            outer,
            base_alpha=base_alpha,
            start_color=str(start_color),
            end_color=str(end_color),
        )
        for piece_index, (a, b, color, opacity) in enumerate(pieces):
            if opacity <= 1.0e-3:
                continue
            piece_id = f"{source_id}:{piece_index}"
            if mode == "stepped_lines":
                result.extend(
                    bond_line_primitives(
                        piece_id,
                        a,
                        b,
                        max(1.0, radius * 8.0),
                        color,
                        alpha=opacity,
                        metadata={
                            "kind": "periodic_fade_stub",
                            "mv_role": "bond",
                            "mv_minor": stub_minor,
                            "atom_indices": [stub.start_atom_index],
                            PERIODIC_FADE_SOURCE: source_id,
                        },
                    )
                )
            else:
                result.append(
                    cylinder_primitive(
                        piece_id,
                        a,
                        b,
                        radius,
                        color,
                        sides=max(6, render_spec.cylinder_sides // 2),
                        alpha=opacity,
                        metadata={
                            "kind": "periodic_fade_stub",
                            "mv_role": "bond",
                            "mv_minor": stub_minor,
                            "atom_indices": [stub.start_atom_index],
                            PERIODIC_FADE_SOURCE: source_id,
                        },
                    )
                )
    if omitted and not result:
        warnings.append(
            "periodic bond fade omitted: backend "
            f"{render_spec.backend!r} cannot express along-bond opacity"
        )
    elif omitted:
        warnings.append(
            "periodic bond fade: some stubs omitted because the active "
            f"backend {render_spec.backend!r} cannot fade them"
        )
    return result, warnings



def drop_unfadable_stub_primitives(
    primitives: Sequence[Any],
) -> tuple[list[Any], list[str]]:
    """Drop fade stubs that lost their cylinder ramp (e.g. after flat shading)."""
    kept: list[Any] = []
    dropped = False
    for primitive in primitives:
        meta = getattr(primitive, "metadata", {}) or {}
        if meta.get(PERIODIC_FADE_RAMP) is not None and getattr(
            primitive, "vertex_normals", None
        ) is None:
            dropped = True
            continue
        kept.append(primitive)
    warnings = []
    if dropped:
        warnings.append(
            "periodic bond fade omitted: flat shading cannot apply an "
            "along-bond opacity ramp on cylinder stubs"
        )
    return kept, warnings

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


def _public_atom_minor(atom: Mapping[str, Any]) -> bool:
    """Minor flag as legacy atom traces read it (public ``is_minor``)."""
    if isinstance(atom, Mapping):
        return bool(atom.get("is_minor", atom.get("_is_minor", False)))
    return bool(getattr(atom, "is_minor", getattr(atom, "_is_minor", False)))


def stamp_minor_latency_meta(
    primitives: Sequence[Any], atoms: Sequence[Mapping[str, Any]]
) -> list[Any]:
    """Give RenderPlan atom/bond primitives the latency meta legacy traces carry.

    Plotly ``_tag_trace`` copies ``mv_role``/``mv_minor`` from primitive
    metadata. Without them, atom and bond traces look major to the runtime
    ``show_minor_only`` restyle, so minor-origin fade stubs (which do carry
    ``mv_minor``) would float over a hidden cell. A bond is minor when either
    endpoint atom is minor.
    """
    from dataclasses import replace

    def atom_minor(index: Any) -> bool:
        try:
            index = int(index)
        except (TypeError, ValueError):
            return False
        return 0 <= index < len(atoms) and _public_atom_minor(atoms[index])

    out: list[Any] = []
    for primitive in primitives:
        meta = getattr(primitive, "metadata", None) or {}
        kind = meta.get("kind")
        if kind not in {"atom", "bond"} or "mv_minor" in meta:
            out.append(primitive)
            continue
        if kind == "atom":
            is_minor = atom_minor(meta.get("atom_index"))
        else:
            is_minor = any(atom_minor(i) for i in (meta.get("atom_indices") or []))
        out.append(
            replace(primitive, metadata={**meta, "mv_role": kind, "mv_minor": is_minor})
        )
    return out
