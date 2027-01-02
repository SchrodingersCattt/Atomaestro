"""Shared style and mesh policy for display-only periodic fade stubs.

Colour, radius, and opacity are resolved here once. CPU and Plotly then
only choose how to tessellate that result. Fade cylinders keep an outward
wall and a single visible surface so a vector fill is not composited twice.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .. import disorder

import numpy as np

if TYPE_CHECKING:
    from .periodic_fade import OutwardStub


@dataclass(frozen=True)
class ResolvedStubStyle:
    """Colour, radius, and opacity shared by every fade backend.

    Backends may still tessellate differently (one analytic ramp versus
    stepped pieces). They must not invent a second reading of endpoint
    colour, atom-group radius, or the opacity ramp.
    """

    start_color: Any
    end_color: Any
    base_alpha: float
    radius: float
    is_minor: bool


def _validate_periodic_bond_opacity(
    value: Any, *, name: str = "periodic_bond_opacity"
) -> float:
    """Reject a tip opacity outside ``[0, 1]``.

    ``RenderSpec``, the CLI, and the style reader all call this. It does not
    clamp: an out-of-range value is the same error at every entry.
    """
    try:
        fade = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite float in [0, 1]") from exc
    if not np.isfinite(fade) or fade < 0.0 or fade > 1.0:
        raise ValueError(f"{name} must be a finite float in [0, 1]")
    return fade


def _endpoint_color(
    atom: Mapping[str, Any],
    index: int | None,
    atom_colors: Mapping[int, Any] | None,
) -> Any:
    """Resolved colour of one stub endpoint, without scanning the atom list."""
    from ..config import element_color

    if atom_colors is not None and index is not None and index in atom_colors:
        return atom_colors[index]
    return (
        atom.get("_render_color")
        or atom.get("_property_color")
        or atom.get("color")
        or element_color(str(atom.get("elem", "C")))
    )


def resolve_stub_style(
    scene: Mapping[str, Any],
    stub: OutwardStub,
    *,
    bond_radius: float,
    style: Mapping[str, Any] | None = None,
    atom_colors: Mapping[int, Any] | None = None,
    atoms: Sequence[Mapping[str, Any]] | None = None,
) -> ResolvedStubStyle:
    """Resolve colour, radius, and opacity once for every backend.

    Radius is ``bond_radius`` times the start atom's atom-group scale.
    ``bond_groups`` are not applied: a stub is not a drawn bond.
    ``style['force_bond_color']`` paints both ends.
    """
    style = dict(style or {})
    atom, partner = stub_endpoints(scene, stub, atoms)
    forced = style.get("force_bond_color")
    if forced:
        start_color = end_color = forced
    else:
        start_color = _endpoint_color(atom, stub.start_atom_index, atom_colors)
        end_color = _endpoint_color(partner, stub.partner_atom_index, atom_colors)
    disorder_mode = style.get("disorder")
    if not disorder_mode:
        disorder_mode = (scene.get("style") or {}).get("disorder", "opacity")
    base_alpha = stub_base_opacity(atom, partner, {"disorder": disorder_mode})
    try:
        scale = float(atom.get("_render_radius_scale", 1.0) or 1.0)
    except (TypeError, ValueError):
        scale = 1.0
    return ResolvedStubStyle(
        start_color=start_color,
        end_color=end_color,
        base_alpha=base_alpha,
        radius=float(bond_radius) * scale,
        is_minor=disorder.is_minor(atom) or disorder.is_minor(partner),
    )


def stub_endpoints(
    scene: Mapping[str, Any],
    stub: OutwardStub,
    atoms: Sequence[Mapping[str, Any]] | None = None,
) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    """``(start_atom, partner_record)`` of a stub."""
    from .periodic_fade import _scene_atoms

    atoms = _scene_atoms(scene, atoms)
    partner_index = stub.partner_atom_index
    if partner_index is not None and 0 <= partner_index < len(atoms):
        return atoms[stub.start_atom_index], atoms[partner_index]
    sources = scene.get("_canonical_source_atoms") or []
    if 0 <= stub.partner_source_index < len(sources):
        return atoms[stub.start_atom_index], sources[stub.partner_source_index]
    return atoms[stub.start_atom_index], {}


def stub_base_opacity(
    start: Mapping[str, Any],
    partner: Mapping[str, Any],
    style: Mapping[str, Any],
) -> float:
    """Core-side stub opacity: the ordinary two-endpoint bond policy.

    The along-bond fade multiplies this value.
    """
    return disorder.bond_opacity(start, partner, style)


def stub_is_minor(
    scene: Mapping[str, Any],
    stub: OutwardStub,
    atoms: Sequence[Mapping[str, Any]] | None = None,
) -> bool:
    """A stub is minor when either endpoint is minor (as ordinary bonds)."""
    start, partner = stub_endpoints(scene, stub, atoms)
    return disorder.is_minor(start) or disorder.is_minor(partner)


def _same_rgb(left: Any, right: Any) -> bool:
    from .geometry import color_to_rgba

    return tuple(color_to_rgba(left)[:3]) == tuple(color_to_rgba(right)[:3])


def _fade_cylinder(
    semantic_id: str,
    start: Any,
    end: Any,
    radius: float,
    color: Any,
    *,
    alpha: float,
    sides: int,
    metadata: Mapping[str, Any],
    ramp: tuple[float, float] | None = None,
    cap_start: bool = True,
    cap_end: bool = True,
) -> Any:
    """One fade cylinder: outward walls, camera-facing surface only.

    The vector painter draws every triangle of a double-sided mesh. A
    transparent cylinder would then composite the near wall and the far wall,
    so the painted opacity would be ``1-(1-α)²``. Keeping the outward-facing
    wall makes the fill opacity the ramp value. Raster cylinders ignore the
    mesh and shade one analytic surface, so this flag does not change PNG.
    """
    from .geometry import cylinder_primitive
    from .periodic_fade import PERIODIC_FADE_RAMP

    stamped = dict(metadata)
    if ramp is not None:
        stamped[PERIODIC_FADE_RAMP] = (float(ramp[0]), float(ramp[1]))
    # An uncapped end is a joint with the other half. The raster cylinder has
    # round ends by default, which would composite that joint twice.
    if not cap_start:
        stamped["_raster_flat_start"] = True
    if not cap_end:
        stamped["_raster_flat_end"] = True
    return cylinder_primitive(
        semantic_id,
        start,
        end,
        radius,
        color,
        sides=sides,
        alpha=alpha,
        metadata=stamped,
        double_sided=False,
        outward_wall=True,
        cap_start=cap_start,
        cap_end=cap_end,
    )


def _ramped_stub_cylinders(
    source_id: str,
    stub: OutwardStub,
    resolved: ResolvedStubStyle,
    outer: float,
    *,
    sides: int,
    metadata: Mapping[str, Any],
) -> list[Any]:
    """Continuous ramp. Two colours split at the midpoint without a joint cap.

    Equal endpoint colours stay one cylinder. Differing colours use the same
    half-bond split as ordinary sticks, and the ramp stays continuous.
    """
    from .periodic_fade import ramp_alpha

    start = np.asarray(stub.start, dtype=float)
    end = np.asarray(stub.end, dtype=float)
    tip = float(ramp_alpha(resolved.base_alpha, outer, 1.0))
    if _same_rgb(resolved.start_color, resolved.end_color):
        return [
            _fade_cylinder(
                source_id,
                start,
                end,
                resolved.radius,
                resolved.start_color,
                alpha=1.0,
                sides=sides,
                metadata=metadata,
                ramp=(float(resolved.base_alpha), tip),
            )
        ]
    mid = 0.5 * (start + end)
    mid_alpha = float(ramp_alpha(resolved.base_alpha, outer, 0.5))
    return [
        _fade_cylinder(
            f"{source_id}:0",
            start,
            mid,
            resolved.radius,
            resolved.start_color,
            alpha=1.0,
            sides=sides,
            metadata=metadata,
            ramp=(float(resolved.base_alpha), mid_alpha),
            cap_end=False,
        ),
        _fade_cylinder(
            f"{source_id}:1",
            mid,
            end,
            resolved.radius,
            resolved.end_color,
            alpha=1.0,
            sides=sides,
            metadata=metadata,
            ramp=(mid_alpha, tip),
            cap_start=False,
        ),
    ]
