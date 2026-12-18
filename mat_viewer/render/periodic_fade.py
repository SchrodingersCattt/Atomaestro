"""Display-only outward periodic extensions with an along-bond opacity gradient.

When ``fade_periodic_bonds`` is enabled, the bonds and atoms that the scene
already draws are left untouched and fully opaque. The only addition is one
render-only "outward stub" per *cut* of the drawn set: a canonical
MolCrysKit bond of an extended (periodic rank >= 1) component whose partner
``(site, image)`` node is not drawn. The stub is opaque where it leaves the
drawn atom and fades along the bond toward the partner, ending at
``periodic_bond_opacity`` (default 0, fully transparent).

Which cuts exist is decided once, in the scene layer, by
:mod:`mat_viewer.scene.boundary` (``resolve_scene_boundary``). That rule
has no display-mode allow-list and no cell-face test: unit cell, formula
unit, asymmetric unit, cluster, crop, slab and supercell scenes all get the
cuts of what they draw. Rank-0 components (finite molecules, molecular
ions) never get a stub, and a shift along a non-periodic axis is never a
periodic neighbour. This module only applies the render policy below.

A stub is a bond between two atoms, so it follows the ordinary two-endpoint
bond policy: it is dropped when either endpoint is hidden (``show_hydrogen``,
``_render_visible``), its base opacity is ``bond_effective_opacity`` over both
endpoints (minor / disordered if either is, lower occupancy), and the fade
ramp multiplies that base. Backends that cannot express an along-bond fade
omit the stubs and record a plan warning instead of drawing opaque fakes.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from .periodic_fade_style import (  # noqa: F401
    _fade_cylinder,
    _ramped_stub_cylinders,
    resolve_stub_style,
    stub_base_opacity,
    stub_endpoints,
    stub_is_minor,
)

if TYPE_CHECKING:
    from .contracts import Primitive, RenderSpec

_GRADIENT_STEPS = 12
PERIODIC_FADE_RAMP = "_periodic_fade_ramp"
PERIODIC_FADE_SOURCE = "_periodic_fade_source"


@dataclass(frozen=True)
class OutwardStub:
    """One render-only periodic continuation leaving the drawn set (one cut)."""

    start: tuple[float, float, float]
    end: tuple[float, float, float]
    start_atom_index: int
    start_source_index: int
    partner_source_index: int
    start_image: tuple[int, int, int]
    partner_image: tuple[int, int, int]
    # Drawn atom standing in for the partner endpoint (the replica at
    # ``partner_image`` when drawn, else another replica of the partner site);
    # ``None`` when the canonical source atom stands in.
    partner_atom_index: int | None = None


STRICT_CELL_FADE_NOTICE = (
    "periodic bond fade is off by default for a strict cell (boundary "
    "replicas disabled): bonds to the omitted face sites are not drawn; pass "
    "--fade-periodic-bonds (fade_periodic_bonds=True) to draw them fading"
)


class PeriodicFadeDefaultWarning(UserWarning):
    """The unset fade switch resolved to off for a strict cell with cuts.

    Raised by the legacy ``mat-vis`` Plotly/Matplotlib CLI path, which has no
    plan-warning list; ``prepare_render`` puts the same text in
    ``RenderPlan.warnings`` and the Dash app shows it on the status banner.
    """


@dataclass(frozen=True)
class PeriodicFadeSwitch:
    """Resolved ``fade_periodic_bonds`` for one scene.

    ``requested`` is the caller's value: ``True``/``False`` when chosen
    explicitly, ``None`` when unset. ``notice`` is the one-sentence default
    notice, set only when it was asked for and applies.
    """

    enabled: bool
    requested: bool | None
    notice: str | None = None


def periodic_fade_scene_is_strict(scene: Mapping[str, Any] | None) -> bool:
    """A strict cell: boundary replicas disabled or strict-wrapped atoms.

    Covers ``--no-boundary-replicas``, ``ViewSpec(include_boundary_replicas=
    False)``, publication assets with ``complete_molecules=False``, the
    one-hop bond-context cell and repeats of any of them (a rebuilt scene
    keeps ``unit_cell_boundary_replicas``).
    """
    if not scene:
        return False
    if scene.get("unit_cell_boundary_replicas", True) is False:
        return True
    atoms = scene.get("draw_atoms") or scene.get("atoms") or ()
    return any(
        isinstance(atom, Mapping) and atom.get("_strict_unit_cell") for atom in atoms
    )


def _requested_fade(value: Any) -> bool | None:
    return None if value is None else bool(value)


def resolve_periodic_fade(
    value: Any,
    scene: Mapping[str, Any] | None = None,
    *,
    with_notice: bool = False,
    visible_atom_indices: set[int] | None = None,
    style: Mapping[str, Any] | None = None,
    atoms: Sequence[Mapping[str, Any]] | None = None,
) -> PeriodicFadeSwitch:
    """The one place where the fade switch is resolved.

    ``value`` is the caller's ``fade_periodic_bonds``: ``True`` or ``False``
    is explicit and wins in every scene. ``None`` (unset) resolves to on,
    except for a strict cell (:func:`periodic_fade_scene_is_strict`), where
    it resolves to off because the cuts toward the omitted face sites would
    fade inside the drawn cell box. With ``with_notice`` the strict default
    carries :data:`STRICT_CELL_FADE_NOTICE` when the scene would draw at
    least one stub: the cuts are counted after the same visibility filters
    as the stubs (``visible_atom_indices``, ``style``, ``atoms`` as for
    :func:`outward_periodic_stubs`). Scenes without visible cuts (molecules,
    no lattice, only hidden partners) get no notice.
    """
    requested = _requested_fade(value)
    if requested is not None:
        return PeriodicFadeSwitch(enabled=requested, requested=requested)
    if not periodic_fade_scene_is_strict(scene):
        return PeriodicFadeSwitch(enabled=True, requested=None)
    notice = None
    if with_notice and scene is not None and periodic_fade_scene_eligible(scene):
        if outward_periodic_stubs(
            scene,
            visible_atom_indices=visible_atom_indices,
            style=style,
            atoms=atoms,
        ):
            notice = STRICT_CELL_FADE_NOTICE
    return PeriodicFadeSwitch(enabled=False, requested=None, notice=notice)


def periodic_fade_enabled(
    style: Mapping[str, Any] | None, scene: Mapping[str, Any] | None = None
) -> bool:
    """Resolved fade switch for a style dict (absent or ``None`` = unset)."""
    return resolve_periodic_fade((style or {}).get("fade_periodic_bonds"), scene).enabled


def periodic_fade_outer_opacity(style: Mapping[str, Any] | None) -> float:
    """Opacity at the outer tip of every outward stub (default 0.0)."""
    from .periodic_fade_style import _validate_periodic_bond_opacity

    raw = (style or {}).get("periodic_bond_opacity", 0.0)
    return _validate_periodic_bond_opacity(raw)


def ramp_alpha(base_alpha: float, tip_opacity: float, t: float) -> float:
    """Resolved opacity along a stub: ``α(t)=α_base*[1-(1-α_tip)*t]``."""
    t = float(np.clip(t, 0.0, 1.0))
    base = max(0.0, min(1.0, float(base_alpha)))
    tip = max(0.0, min(1.0, float(tip_opacity)))
    return base * (1.0 - (1.0 - tip) * t)


def _scene_pbc(scene: Mapping[str, Any]) -> tuple[bool, bool, bool]:
    from ..scene.boundary import scene_pbc

    return scene_pbc(scene)


def periodic_fade_scene_eligible(scene: Mapping[str, Any]) -> bool:
    """Whether ``scene`` can produce any outward stub, whatever the style.

    This is the style-independent gate of :func:`outward_periodic_stubs`
    (``boundary_scene_eligible``): a lattice, a periodic axis, canonical
    bond records and an extended (rank >= 1) component. There is no
    display-mode gate. A scene that fails it yields no stubs for any style,
    so callers may treat the fade style inputs as irrelevant to it.
    """
    from ..scene.boundary import boundary_scene_eligible

    return boundary_scene_eligible(scene)


def _endpoint_visible(atom: Mapping[str, Any], style: Mapping[str, Any]) -> bool:
    """Endpoint filter shared with ordinary bonds (``prepare_render``).

    An endpoint is hidden by ``_render_visible``/``visible`` False, by
    ``show_hydrogen`` False for H/D, and by ``show_minor`` False for a minor
    atom. A stub with a hidden endpoint is not drawn.
    """
    if not bool(atom.get("_render_visible", atom.get("visible", True))):
        return False
    element = str(atom.get("elem") or atom.get("element") or "").strip().capitalize()
    if not bool(style.get("show_hydrogen", True)) and element in {"H", "D"}:
        return False
    return bool(style.get("show_minor", True)) or not _public_atom_minor(atom)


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


def outward_periodic_stubs(
    scene: Mapping[str, Any],
    *,
    visible_atom_indices: set[int] | None = None,
    style: Mapping[str, Any] | None = None,
    atoms: Sequence[Mapping[str, Any]] | None = None,
) -> list[OutwardStub]:
    """Return the visible cuts of the drawn set as outward stubs.

    The cuts come from :func:`mat_viewer.scene.boundary.resolve_scene_boundary`
    (one per canonical bond of an extended component whose partner
    ``(site, image)`` node is not drawn, in every display mode). This
    wrapper only applies the ordinary two-endpoint visibility policy: the
    start must be visible (``visible_atom_indices`` replaces that filter
    with the RenderPlan atom set) and every drawn stand-in of the partner
    site, or the canonical source atom when none is drawn, must pass the
    same ``show_hydrogen`` / ``_render_visible`` / ``show_minor`` filter.
    ``show_minor_only`` keeps a stub only when either endpoint is minor.
    """
    if not periodic_fade_scene_eligible(scene):
        return []
    atoms = _scene_atoms(scene, atoms)
    if not atoms:
        return []
    from ..scene.boundary import resolve_scene_boundary

    style = dict(style or {})
    # A scene assembled without hydrogens also hides them as stub partners.
    style.setdefault("show_hydrogen", scene.get("show_hydrogen", True))
    if visible_atom_indices is not None:
        allowed = set(visible_atom_indices)
    else:
        allowed = {i for i, atom in enumerate(atoms) if _endpoint_visible(atom, style)}
    if not allowed:
        return []
    minor_only = bool(style.get("show_minor_only", False))
    sources = list(scene.get("_canonical_source_atoms") or [])

    stubs: list[OutwardStub] = []
    for cut in resolve_scene_boundary(scene, atoms=atoms).cuts:
        start_index = next(
            (index for index in cut.start_atom_indices if index in allowed), None
        )
        if start_index is None:
            continue
        stand_ins = [atoms[index] for index in cut.partner_stand_in_indices]
        if not stand_ins and 0 <= cut.partner_source_index < len(sources):
            stand_ins = [sources[cut.partner_source_index]]
        # Ordinary-bond endpoint policy: no stub toward a hidden atom.
        if not stand_ins or not all(
            _endpoint_visible(record, style) for record in stand_ins
        ):
            continue
        atom = atoms[start_index]
        if minor_only and not (
            _public_atom_minor(atom) or _public_atom_minor(stand_ins[0])
        ):
            continue
        start = np.asarray(atom.get("cart"), dtype=float)
        offset = np.asarray(cut.end, dtype=float) - np.asarray(cut.start, dtype=float)
        end = start + offset
        stubs.append(
            OutwardStub(
                start=tuple(float(v) for v in start),
                end=tuple(float(v) for v in end),
                start_atom_index=int(start_index),
                start_source_index=int(cut.start_source_index),
                partner_source_index=int(cut.partner_source_index),
                start_image=cut.start_image,
                partner_image=cut.partner_image,
                partner_atom_index=cut.partner_atom_index,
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
    """Plotly meta for a stub trace: bond role + bond (either-endpoint) minor flag."""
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
    """Plotly traces for outward stubs (stepped gradient; legacy build_figure).

    The switch is resolved with :func:`resolve_periodic_fade`. The strict
    default notice is reported by the callers that own a user channel (the
    legacy CLI and the Dash status banner), not from this trace builder,
    which also runs in the Dash render worker.
    """
    if not periodic_fade_enabled(style, scene):
        return []
    stubs = outward_periodic_stubs(scene, style=style)
    if not stubs:
        return []
    outer = periodic_fade_outer_opacity(style)
    bond_radius = max(0.04, float(style.get("bond_radius", 0.15)))
    atoms = scene.get("draw_atoms") or scene.get("atoms") or []
    # Group key carries colour, opacity, radius, and the bond minor flag so
    # each trace matches the shared stub style and can be hidden with major
    # bonds by the runtime show_minor_only restyle.
    groups: dict[tuple[str, str, str, bool], list[tuple[np.ndarray, np.ndarray]]] = {}
    for stub in stubs:
        if stub.start_atom_index < 0 or stub.start_atom_index >= len(atoms):
            continue
        resolved = resolve_stub_style(
            scene, stub, bond_radius=bond_radius, style=style, atoms=atoms
        )
        for start, end, color, opacity in gradient_pieces(
            stub,
            outer,
            base_alpha=resolved.base_alpha,
            start_color=str(resolved.start_color),
            end_color=str(resolved.end_color),
        ):
            if opacity <= 1.0e-3:
                continue
            key = (
                str(color),
                f"{opacity:.2f}",
                f"{resolved.radius:.4f}",
                resolved.is_minor,
            )
            groups.setdefault(key, []).append((start, end))
    traces: list[dict[str, Any]] = []
    if lines:
        for (color, opacity_bin, radius_bin, is_minor), segments in groups.items():
            radius = float(radius_bin)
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
                        "width": max(1.5, 2.0 * radius * 20.0),
                    },
                    "opacity": float(opacity_bin),
                    "hoverinfo": "skip",
                    "showlegend": False,
                    "meta": _stub_trace_meta(is_minor),
                }
            )
        return traces
    from .meshes import _cylinder_mesh_batch

    for (color, opacity_bin, radius_bin, is_minor), segments in groups.items():
        # Side count is mesh tessellation. Colour and radius come from
        # ``ResolvedStubStyle``; Plotly has no RenderSpec cylinder setting.
        vertices, triangles = _cylinder_mesh_batch(
            segments, float(radius_bin), sides=6
        )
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
    """Build render-only outward stubs; return ``(primitives, warnings)``.

    ``render_spec.fade_periodic_bonds`` is resolved here with
    :func:`resolve_periodic_fade`; the strict-cell default notice, when it
    applies, is the first warning.
    """
    from .geometry import bond_line_primitives
    from .representations import bond_stroke_for

    switch = resolve_periodic_fade(
        render_spec.fade_periodic_bonds,
        scene,
        with_notice=True,
        visible_atom_indices=set(atom_reps),
        style={"show_hydrogen": render_spec.show_hydrogen},
        atoms=atoms,
    )
    warnings: list[str] = [switch.notice] if switch.notice else []
    if not switch.enabled:
        return [], warnings
    visible = set(atom_reps)
    # Starts come from the RenderPlan atom set; partners pass the same
    # show_hydrogen / _render_visible filter prepare_render applies to atoms.
    stubs = outward_periodic_stubs(
        scene,
        visible_atom_indices=visible,
        style={"show_hydrogen": render_spec.show_hydrogen},
        atoms=atoms,
    )
    if not stubs:
        return [], warnings
    outer = periodic_fade_outer_opacity(
        {"periodic_bond_opacity": render_spec.periodic_bond_opacity}
    )
    result: list[Primitive] = []
    omitted = False
    for stub_index, stub in enumerate(stubs):
        if stub.start_atom_index not in atom_reps:
            continue
        representation = atom_reps.get(
            stub.start_atom_index, default_representation
        )
        # Two-endpoint stroke rule; an undrawn partner image takes the start's.
        partner_representation = atom_reps.get(
            stub.partner_atom_index, representation
        )
        stroke = bond_stroke_for(representation, partner_representation)
        if stroke is None:
            continue
        mode = _draw_mode(render_spec, stroke)
        if mode == "omit":
            omitted = True
            continue
        disorder = render_spec.disorder or (scene.get("style") or {}).get(
            "disorder", "opacity"
        )
        resolved = resolve_stub_style(
            scene,
            stub,
            bond_radius=render_spec.bond_radius,
            style={"disorder": disorder},
            atom_colors=atom_colors,
            atoms=atoms,
        )
        if resolved.base_alpha <= 1.0e-12:
            continue
        source_id = f"periodic_fade:{stub_index}"
        stub_meta = {
            "kind": "periodic_fade_stub",
            "mv_role": "bond",
            "mv_minor": resolved.is_minor,
            "atom_indices": [stub.start_atom_index],
            PERIODIC_FADE_SOURCE: source_id,
        }
        if mode == "ramped_cylinder":
            result.extend(
                _ramped_stub_cylinders(
                    source_id,
                    stub,
                    resolved,
                    outer,
                    sides=render_spec.cylinder_sides,
                    metadata=stub_meta,
                )
            )
            continue
        pieces = gradient_pieces(
            stub,
            outer,
            base_alpha=resolved.base_alpha,
            start_color=str(resolved.start_color),
            end_color=str(resolved.end_color),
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
                        max(1.0, resolved.radius * 8.0),
                        color,
                        alpha=opacity,
                        metadata=dict(stub_meta),
                    )
                )
            else:
                result.append(
                    _fade_cylinder(
                        piece_id,
                        a,
                        b,
                        resolved.radius,
                        color,
                        alpha=opacity,
                        sides=max(6, render_spec.cylinder_sides // 2),
                        metadata=dict(stub_meta),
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
