"""Shared style and mesh policy for display-only periodic fade stubs.

Colour, radius, and opacity are resolved here once. CPU and Plotly then
only choose how to tessellate that result. Fade cylinders keep an outward
wall and a single visible surface so a vector fill is not composited twice.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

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
    from .periodic_fade import _public_atom_minor

    style = dict(style or {})
    atom, partner = stub_endpoints(scene, stub, atoms)
    forced = style.get("force_bond_color")
    if forced:
        start_color = end_color = forced
    else:
        start_color = _endpoint_color(atom, stub.start_atom_index, atom_colors)
        end_color = _endpoint_color(partner, stub.partner_atom_index, atom_colors)
    disorder = style.get("disorder")
    if not disorder:
        disorder = (scene.get("style") or {}).get("disorder", "opacity")
    base_alpha = stub_base_opacity(atom, partner, {"disorder": disorder})
    try:
        scale = float(atom.get("_render_radius_scale", 1.0) or 1.0)
    except (TypeError, ValueError):
        scale = 1.0
    return ResolvedStubStyle(
        start_color=start_color,
        end_color=end_color,
        base_alpha=base_alpha,
        radius=float(bond_radius) * scale,
        is_minor=_public_atom_minor(atom) or _public_atom_minor(partner),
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


def _explicit_atom_opacity(atom: Mapping[str, Any]) -> float | None:
    """Atom-group opacity override on an endpoint, if one was applied."""
    try:
        value = max(0.0, min(1.0, float(atom.get("_render_opacity_scale", 1.0))))
    except (TypeError, ValueError):
        return None
    if value < 0.999 or atom.get("_render_opacity_group_id") is not None:
        return value
    return None


def _occupancy(atom: Mapping[str, Any]) -> float:
    try:
        return float(atom.get("occ", atom.get("occupancy", 1.0)))
    except (TypeError, ValueError):
        return 1.0


def stub_base_opacity(
    start: Mapping[str, Any],
    partner: Mapping[str, Any],
    style: Mapping[str, Any],
) -> float:
    """Core-side stub opacity: the ordinary two-endpoint bond policy.

    The synthetic bond record carries the fields scene assembly copies onto a
    drawn bond, so ``bond_effective_opacity`` resolves it as it would a drawn
    bond between the same two atoms. An atom-group opacity on either endpoint
    can only lower the result. The along-bond fade multiplies this value.
    """
    from ..style.disorder import atom_is_disordered, bond_effective_opacity
    from .periodic_fade import _public_atom_minor

    bond = {
        "is_minor": _public_atom_minor(start) or _public_atom_minor(partner),
        "is_disordered": atom_is_disordered(start) or atom_is_disordered(partner),
        "occ": min(_occupancy(start), _occupancy(partner)),
    }
    alpha = float(bond_effective_opacity(bond, style, atom_i=start, atom_j=partner))
    for endpoint in (start, partner):
        explicit = _explicit_atom_opacity(endpoint)
        if explicit is not None:
            alpha = min(alpha, explicit)
    return alpha


def stub_is_minor(
    scene: Mapping[str, Any],
    stub: OutwardStub,
    atoms: Sequence[Mapping[str, Any]] | None = None,
) -> bool:
    """A stub is minor when either endpoint is minor (as ordinary bonds)."""
    from .periodic_fade import _public_atom_minor

    start, partner = stub_endpoints(scene, stub, atoms)
    return _public_atom_minor(start) or _public_atom_minor(partner)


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
