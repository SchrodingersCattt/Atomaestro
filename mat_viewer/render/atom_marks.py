"""Display marks on atoms and bonds, and depth fading, as plan primitives.

Marks are silhouettes: an outline around an atom or along a bond, a halo around
an atom, and the empty sector of a partially occupied site. All sizes are in Å
(``docs/architecture/rendering-contract.md``). Each mark is compiled once the
camera is known, into unlit flat meshes that face it, so the CPU raster, CPU
vector and Matplotlib backends draw the same geometry with no code of their
own. A mark belongs to the view it was compiled for: an interactive backend
does not turn it with the camera, and the plan says so in its warnings.

Style keys (atom groups unless noted; ``validate_mark_style`` is the schema):

``outline_width``, ``outline_color``, ``outline_dash``
    Ring just inside the silhouette. Without a colour it is a darker shade of
    the atom. The dash is ``(on, off)``. Bond groups accept width and colour.
``halo_width``, ``halo_color``, ``halo_gap``, ``halo_layer``
    Ring starting ``halo_gap`` outside the silhouette (0: a filled disc).
    ``back`` lies behind the whole structure and hides none of it; ``front``
    lies in front of it.
``dash`` (bond groups only)
    ``(on, off)``: the bond is drawn as separate short pieces.
``depth_fade``
    ``False`` keeps the matched atoms or bonds out of ``RenderSpec.depth_fade``.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import replace
from typing import Any

import numpy as np

from .camera import CameraTransform
from .contracts import CameraSpec, LinePrimitive, Primitive, RenderSpec, TriangleMeshPrimitive
from .geometry import bond_line_primitives, bond_primitives, color_to_rgba

MARK_KIND = "atom_mark"
HALO_LAYERS = ("back", "front")
ATOM_MARK_KEYS = (
    "outline_width", "outline_color", "outline_dash",
    "halo_width", "halo_color", "halo_gap", "halo_layer", "depth_fade",
)
BOND_MARK_KEYS = ("outline_width", "outline_color", "dash", "depth_fade")
DEFAULT_HALO_COLOR = "#F2C14E"
DEFAULT_HALO_WIDTH_A = 0.25
DEFAULT_OUTLINE_WIDTH_A = 0.03
# An outline without a colour is the atom colour times this factor.
AUTO_OUTLINE_SHADE = 0.35
# Clearance (Å) that keeps a mark off the surface it is drawn on.
_CLEARANCE_A = 1.0e-3
# Clearance (Å) between a halo layer and the structure.
_LAYER_CLEARANCE_A = 0.5
_ARC_STEP_RAD = 2.0 * np.pi / 64
_UNLIT = {"ambient": 1.0, "diffuse": 0.0}


def _number(name: str, value: Any, *, zero: bool) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number")
    value = float(value)
    if not np.isfinite(value) or value < 0.0 or (value == 0.0 and not zero):
        raise ValueError(f"{name} must be finite and {'>= 0' if zero else '> 0'}")
    return value


def _dash(name: str, value: Any) -> tuple[float, float] | None:
    if value is None or len(value) == 0:
        return None
    if len(value) != 2:
        raise ValueError(f"{name} must be [on, off] in angstrom")
    return _number(name, value[0], zero=False), _number(name, value[1], zero=False)


def validate_mark_style(group: Mapping[str, Any], keys: Sequence[str]) -> dict[str, Any]:
    """Return the mark overrides of one group rule as ``_render_*`` fields."""
    result: dict[str, Any] = {}
    for key in keys:
        value = group.get(key)
        if value is None:
            continue
        if key in {"outline_width", "halo_width", "halo_gap"}:
            value = _number(key, value, zero=True)
        elif key in {"outline_dash", "dash"}:
            value = _dash(key, value)
        elif key == "halo_layer":
            if value not in HALO_LAYERS:
                raise ValueError("halo_layer must be back or front")
        elif key == "depth_fade":
            if not isinstance(value, bool):
                raise TypeError("depth_fade must be true or false")
        else:
            color_to_rgba(value)
        result[f"_render_{key}"] = value
    return result


def dash_intervals(length: float, dash: tuple[float, float] | None) -> list[tuple[float, float]]:
    """Fractions of a stroke that are drawn, starting and ending on a dash.

    Dash and gap are scaled by one factor so that both ends are covered.
    """
    if dash is None or length <= dash[0]:
        return [(0.0, 1.0)]
    count = max(2, int(round((length + dash[1]) / (dash[0] + dash[1]))))
    scale = length / (count * dash[0] + (count - 1) * dash[1])
    on, step = scale * dash[0], scale * (dash[0] + dash[1])
    return [(k * step / length, (k * step + on) / length) for k in range(count)]


def dashed_bond_pieces(
    start: np.ndarray, end: np.ndarray, dash: tuple[float, float],
    trim: tuple[float, float],
) -> list[tuple[np.ndarray, np.ndarray]]:
    """Drawn pieces of a dashed bond between the two atom surfaces.

    ``trim`` holds the two atom radii. Atoms that touch leave no piece.
    """
    length = float(np.linalg.norm(end - start))
    if length <= sum(trim) + 1.0e-6:
        return []
    axis = (end - start) / length
    first, span = start + axis * trim[0], length - sum(trim)
    return [
        (first + axis * span * low, first + axis * span * high)
        for low, high in dash_intervals(span, dash)
    ]


def dashed_bond_primitives(
    semantic_id: str, start: np.ndarray, end: np.ndarray, dash: tuple[float, float],
    radius: float, colors: tuple[Any, Any], *, trim: tuple[float, float],
    lines: bool, sides: int, alpha: float, metadata: dict[str, Any],
) -> list[Primitive]:
    """Short sticks (or line strokes), each in the colour of the nearer atom."""
    result: list[Primitive] = []
    # Rounded stick ends are as long as the bond radius and would fill the gaps.
    metadata = {**metadata, "_raster_flat_ends": True}
    pieces = dashed_bond_pieces(start, end, dash, trim)
    for index, (low, high) in enumerate(pieces):
        color = colors[0] if 2 * index < len(pieces) else colors[1]
        name = f"{semantic_id}:dash{index}"
        if lines:
            result += bond_line_primitives(
                name, low, high, max(1.0, radius * 8.0), color, alpha=alpha, metadata=metadata)
        else:
            result += bond_primitives(
                name, low, high, radius, color, sides=sides, alpha=alpha, metadata=metadata)
    return result


class _View:
    """Camera frame at a point: screen axes, direction to the eye, and depth."""

    def __init__(self, camera: CameraSpec):
        transform = CameraTransform(camera, 2, 2)
        rotation = transform.view_matrix[:3, :3]
        self.camera, self.transform = camera, transform
        self.right, self.up, self.back = rotation
        self.eye = np.asarray(camera.position, dtype=float)
        self.perspective = camera.projection == "perspective"

    def depth(self, point: np.ndarray) -> float:
        return -float(self.transform.world_to_camera(np.asarray(point)[None, :])[0, 2])

    def silhouette(self, center: np.ndarray, radius: float):
        """``(centre, axis u, axis v, radius, direction to the eye)`` of a sphere's rim."""
        if not self.perspective:
            return center, self.right, self.up, radius, self.back
        toward = self.eye - center
        distance = float(np.linalg.norm(toward))
        toward = toward / max(distance, 1.0e-12)
        ratio = min(radius / max(distance, 1.0e-12), 0.999)
        u = np.cross(self.up, toward)
        u /= max(float(np.linalg.norm(u)), 1.0e-12)
        return (
            center + toward * radius * ratio, u, np.cross(toward, u),
            radius * np.sqrt(1.0 - ratio * ratio), toward,
        )

    def slide(self, points: np.ndarray, anchor: np.ndarray, depth: float) -> np.ndarray:
        """Move points along the view rays; their projection does not change."""
        depth = float(np.clip(depth, self.camera.near * 1.001, self.camera.far * 0.999))
        old = self.depth(anchor)
        if self.perspective:
            return self.eye + (points - self.eye) * depth / max(old, 1.0e-12)
        return points + self.back * (old - depth)


def _strip(inner: np.ndarray, outer: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    count = len(inner)
    index = np.arange(count - 1)
    triangles = np.concatenate((
        np.stack((index, index + count, index + 1), axis=1),
        np.stack((index + 1, index + count, index + count + 1), axis=1),
    ))
    return np.vstack((inner, outer)), triangles


def _ring(center, u, v, inner: float, outer: float, arcs) -> tuple[np.ndarray, np.ndarray]:
    vertices, triangles, offset = [], [], 0
    for low, high in arcs:
        steps = max(2, int(np.ceil((high - low) / _ARC_STEP_RAD)) + 1)
        angle = np.linspace(low, high, steps)
        # Counter-clockwise from the top, so the filled part of a sector runs clockwise.
        rim = -np.sin(angle)[:, None] * u + np.cos(angle)[:, None] * v
        points, faces = _strip(center + inner * rim, center + outer * rim)
        vertices.append(points)
        triangles.append(faces + offset)
        offset += len(points)
    return np.vstack(vertices), np.vstack(triangles)


def _mark(semantic_id: str, mesh, rgba, **metadata: Any) -> TriangleMeshPrimitive:
    vertices, triangles = mesh
    return TriangleMeshPrimitive(
        semantic_id=semantic_id, vertices=vertices, triangles=triangles, rgba=rgba,
        metadata={"kind": MARK_KIND, "material": _UNLIT, **metadata},
    )


def _outline_rgba(style: Mapping[str, Any], fill, alpha: float):
    color = style.get("_render_outline_color")
    if color is not None:
        rgba = color_to_rgba(color)
        return (*rgba[:3], rgba[3] * alpha)
    return (*(AUTO_OUTLINE_SHADE * channel for channel in fill[:3]), alpha)


def _atom_marks(primitive, style, view: _View, sector: float, background, extent):
    meta = primitive.metadata
    index = meta["atom_index"]
    center = np.asarray(meta["_raster_center"], dtype=float)
    size = float(meta["_raster_radius"])
    rim, u, v, radius, toward = view.silhouette(center, size)
    alpha = primitive.rgba[3]
    width = min(float(style.get("_render_outline_width", 0.0)), size)
    if sector > 0.0 and width == 0.0:
        width = min(DEFAULT_OUTLINE_WIDTH_A, size)
    scale = radius / size
    result = []
    edge = _outline_rgba(style, primitive.rgba, alpha)
    if width > 0.0:
        dash = style.get("_render_outline_dash")
        arcs = [(0.0, 2.0 * np.pi)]
        if dash is not None:
            around = 2.0 * np.pi * size
            count = max(3, int(round(around / sum(dash))))
            on = 2.0 * np.pi / count * dash[0] / sum(dash)
            arcs = [(2.0 * np.pi * k / count, 2.0 * np.pi * k / count + on) for k in range(count)]
        # The ring clears the sphere surface at its inner edge.
        lift = np.sqrt(max(size**2 - (size - width) ** 2, 0.0)) + _CLEARANCE_A
        mesh = _ring(rim, u, v, (size - width) * scale, radius, arcs)
        mesh = (view.slide(mesh[0], rim, view.depth(rim) - lift), mesh[1])
        result.append(_mark(f"{primitive.semantic_id}:outline", mesh, edge,
                            mark="outline", atom_index=index))
    if sector > 0.0:
        inner = (size - width) * scale
        angle = 2.0 * np.pi * min(sector, 1.0)
        lift = size + _CLEARANCE_A
        mesh = _ring(rim, u, v, 0.0, inner, [(0.0, angle)])
        mesh = (view.slide(mesh[0], rim, view.depth(rim) - lift), mesh[1])
        result.append(_mark(f"{primitive.semantic_id}:sector", mesh,
                            (*background[:3], 1.0), mark="sector", atom_index=index))
        for k, theta in enumerate((0.0, angle)):
            along = -np.sin(theta) * u + np.cos(theta) * v
            across = (np.cos(theta) * u + np.sin(theta) * v) * width * scale / 2.0
            ends = np.array([rim, rim + along * inner])
            mesh = _strip(ends - across, ends + across)
            mesh = (view.slide(mesh[0], rim, view.depth(rim) - lift - _CLEARANCE_A), mesh[1])
            result.append(_mark(f"{primitive.semantic_id}:sector-edge{k}", mesh, edge,
                                mark="outline", atom_index=index))
    halo_color = style.get("_render_halo_color")
    halo_width = style.get("_render_halo_width")
    if halo_color is not None or halo_width:
        halo_width = DEFAULT_HALO_WIDTH_A if halo_width is None else halo_width
    if halo_width:
        gap = float(style.get("_render_halo_gap", 0.0))
        layer = style.get("_render_halo_layer", "back")
        inner = size + gap if gap > 0.0 or layer == "front" else 0.0
        mesh = _ring(rim, u, v, inner * scale, (size + gap + halo_width) * scale,
                     [(0.0, 2.0 * np.pi)])
        near, far = extent
        depth = far + _LAYER_CLEARANCE_A if layer == "back" else near - _LAYER_CLEARANCE_A
        mesh = (view.slide(mesh[0], rim, depth), mesh[1])
        result.append(_mark(f"{primitive.semantic_id}:halo", mesh,
                            color_to_rgba(halo_color or DEFAULT_HALO_COLOR),
                            mark="halo", atom_index=index))
    return result


def _bond_outline(primitive, style, view: _View):
    meta = primitive.metadata
    start = np.asarray(meta["_raster_start"], dtype=float)
    end = np.asarray(meta["_raster_end"], dtype=float)
    size = float(meta["_raster_radius"])
    width = min(float(style.get("_render_outline_width", 0.0)), size)
    middle = 0.5 * (start + end)
    toward = view.eye - middle if view.perspective else view.back
    across = np.cross(end - start, toward)
    norm = float(np.linalg.norm(across))
    if width <= 0.0 or norm < 1.0e-6 * max(float(np.linalg.norm(toward)), 1.0):
        return None  # seen end-on: no straight edge
    across /= norm
    toward = np.cross(across, end - start)
    toward /= float(np.linalg.norm(toward))
    if float(toward @ (view.eye - middle)) < 0.0:
        toward = -toward
    ends = np.array([start, end]) + toward * (
        np.sqrt(max(size**2 - (size - width) ** 2, 0.0)) + _CLEARANCE_A
    )
    first = _strip(ends + across * (size - width), ends + across * size)
    second = _strip(ends - across * (size - width), ends - across * size)
    mesh = np.vstack((first[0], second[0])), np.vstack((first[1], second[1] + 4))
    return _mark(f"{primitive.semantic_id}:outline", mesh,
                 _outline_rgba(style, primitive.rgba, primitive.rgba[3]),
                 mark="outline", atom_indices=list(meta.get("atom_indices") or ()))


def _is_shape(primitive: Any, shape: str, kind: str) -> bool:
    return (
        isinstance(primitive, TriangleMeshPrimitive)
        and primitive.metadata.get("kind") == kind
        and primitive.metadata.get("_raster_shape") == shape
    )


def _wants_mark(style: Mapping[str, Any]) -> bool:
    return bool(
        style.get("_render_outline_width") or style.get("_render_halo_width")
        or style.get("_render_halo_color")
    )


def mark_primitives(
    primitives: Sequence[Primitive],
    camera: CameraSpec,
    *,
    atom_styles: Mapping[int, Mapping[str, Any]],
    bond_styles: Mapping[str, Mapping[str, Any]],
    empty_fractions: Mapping[int, float],
    background: Sequence[float],
) -> tuple[list[TriangleMeshPrimitive], list[str]]:
    """Build every mark for one camera.

    ``atom_styles`` is keyed by display index, ``bond_styles`` by the bond part
    of the semantic id (``bond:<n>:<i>-<j>``). Atoms that are not drawn as
    spheres (ORTEP ellipsoids, wireframe) take no mark and are reported.
    """
    if not empty_fractions and not any(
        map(_wants_mark, (*atom_styles.values(), *bond_styles.values()))
    ):
        return [], []
    view = _View(camera)
    spheres = [item for item in primitives if _is_shape(item, "sphere", "atom")]
    depths = [
        (view.depth(np.asarray(item.metadata["_raster_center"])), item.metadata["_raster_radius"])
        for item in spheres
    ]
    extent = (
        (min(d - r for d, r in depths), max(d + r for d, r in depths)) if depths else (0.0, 0.0)
    )
    result: list[TriangleMeshPrimitive] = []
    marked = set()
    for item in spheres:
        index = item.metadata["atom_index"]
        marked.add(index)
        style, empty = atom_styles.get(index, {}), empty_fractions.get(index, 0.0)
        if empty > 0.0 or _wants_mark(style):
            result += _atom_marks(item, style, view, empty, background, extent)
    for item in primitives:
        if _is_shape(item, "cylinder", "bond"):
            style = bond_styles.get(":".join(item.semantic_id.split(":")[:3]), {})
            if (outline := _bond_outline(item, style, view)) is not None:
                result.append(outline)
    wanted = {i for i, style in atom_styles.items() if _wants_mark(style)} | set(empty_fractions)
    skipped = len(wanted - marked)
    warnings = [
        f"{skipped} atoms are not drawn as spheres; their outline, halo or occupancy sector was skipped"
    ] if skipped else []
    return result, warnings


def _anchor(primitive: Primitive) -> np.ndarray | None:
    meta = primitive.metadata
    if "_raster_center" in meta:
        return np.asarray(meta["_raster_center"], dtype=float)
    if "_raster_start" in meta:
        return 0.5 * (np.asarray(meta["_raster_start"]) + np.asarray(meta["_raster_end"]))
    if isinstance(primitive, TriangleMeshPrimitive):
        return np.mean(primitive.vertices, axis=0)
    if isinstance(primitive, LinePrimitive):
        return np.mean(primitive.segments, axis=(0, 1))
    return None


def fade_with_depth(
    primitives: Sequence[Primitive],
    camera: CameraSpec,
    *,
    strength: float,
    span: float,
    background: Sequence[float],
    exempt_atoms: frozenset[int] = frozenset(),
    exempt_bonds: frozenset[str] = frozenset(),
) -> list[Primitive]:
    """Blend atoms, bonds and their outlines toward the background with depth.

    The nearest atom keeps its colour. The blend grows linearly and reaches
    ``strength`` at the farthest atom, or at ``span`` Å when the structure is
    thinner than that. Opacity and geometry do not change.
    """
    if strength <= 0.0:
        return list(primitives)
    view = _View(camera)
    depth_of_atom = {
        item.metadata["atom_index"]: view.depth(_anchor(item))
        for item in primitives
        if item.metadata.get("kind") == "atom" and _anchor(item) is not None
    }
    if not depth_of_atom:
        return list(primitives)
    near = min(depth_of_atom.values())
    scale = strength / max(max(depth_of_atom.values()) - near, span)
    white = np.asarray(background[:3], dtype=float)
    result: list[Primitive] = []
    for item in primitives:
        meta, identity = item.metadata, item.semantic_id.split(":")
        is_atom = identity[0] == "atom" and meta.get("kind") != "atom_label"
        if meta.get("mark") in {"halo", "sector"}:
            is_atom = False  # a halo is an annotation; a sector already is background
        is_bond = identity[0] == "bond" and ":".join(identity[:3]) not in exempt_bonds
        if is_atom:
            index = int(identity[1])
            is_atom = index in depth_of_atom and index not in exempt_atoms
        if not (is_atom or is_bond):
            result.append(item)
            continue
        depth = depth_of_atom[index] if is_atom else view.depth(_anchor(item))
        blend = float(np.clip((depth - near) * scale, 0.0, strength))
        rgb = np.asarray(item.rgba[:3]) * (1.0 - blend) + white * blend
        result.append(replace(item, rgba=(*np.clip(rgb, 0.0, 1.0), item.rgba[3])))
    return result


def _bond_key(index: int, bond: Any) -> str:
    """The bond part of the semantic id that ``prepare_render`` gives a bond."""
    first = next(bond[k] for k in ("left_global_index", "i", "start_index", "atom_i") if k in bond)
    second = next(bond[k] for k in ("right_global_index", "j", "end_index", "atom_j") if k in bond)
    return f"bond:{index}:{int(first)}-{int(second)}"


def finish_marks(
    primitives: Sequence[Primitive],
    camera: CameraSpec,
    *,
    render_spec: RenderSpec,
    atoms: Sequence[Mapping[str, Any]],
    bonds: Sequence[Mapping[str, Any]],
    visible: Collection[int],
    occupancy_sectors: bool,
    refit: Callable[[Sequence[Primitive]], CameraSpec] | None,
) -> tuple[list[Primitive], CameraSpec, list[str]]:
    """Add the marks of tagged atoms and bonds, then fade everything with depth.

    ``refit`` frames an automatic camera again, because a halo reaches beyond
    the atoms; it keeps the view direction, so the marks stay valid.
    """
    drawn = [item.metadata for item in primitives if item.metadata.get("kind") == "atom"]
    atom_styles = {index: atom for index, atom in enumerate(atoms) if index in visible}
    empty_fractions = {
        meta["atom_index"]: 1.0 - meta["occupancy"] for meta in drawn
        if occupancy_sectors and meta["is_disordered"] and meta["occupancy"] < 1.0
    }
    bond_styles = {
        _bond_key(index, bond): bond for index, bond in enumerate(bonds)
        if any(f"_render_{key}" in bond for key in BOND_MARK_KEYS)
    }
    marks, warnings = mark_primitives(
        primitives, camera, atom_styles=atom_styles, bond_styles=bond_styles,
        empty_fractions=empty_fractions, background=render_spec.background,
    )
    result = list(primitives)
    if marks:
        result = sorted((*result, *marks), key=lambda primitive: primitive.semantic_id)
        if refit is not None:
            camera = refit(result)
    result = fade_with_depth(
        result, camera, strength=render_spec.depth_fade, span=render_spec.depth_fade_span,
        background=render_spec.background,
        exempt_atoms=frozenset(
            index for index, atom in atom_styles.items() if atom.get("_render_depth_fade") is False
        ),
        exempt_bonds=frozenset(
            key for key, bond in bond_styles.items() if bond.get("_render_depth_fade") is False
        ),
    )
    if (marks or render_spec.depth_fade > 0.0) and render_spec.backend == "plotly":
        warnings.append(
            "outlines, halos, occupancy sectors and depth fading are computed for "
            "the initial camera; they do not follow an interactive rotation"
        )
    return result, camera, warnings


__all__ = [
    "ATOM_MARK_KEYS",
    "BOND_MARK_KEYS",
    "MARK_KIND",
    "dash_intervals",
    "dashed_bond_pieces",
    "dashed_bond_primitives",
    "fade_with_depth",
    "finish_marks",
    "mark_primitives",
    "validate_mark_style",
]
