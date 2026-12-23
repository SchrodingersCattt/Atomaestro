"""Geometry-cache key for display-only periodic fade stubs.

``plotly_periodic_fade_traces`` bakes each stub piece's resolved opacity into
its trace: the along-bond ramp toward ``periodic_bond_opacity`` multiplies the
ordinary two-endpoint bond opacity (``stub_base_opacity``), which reads the
disorder style, the major/minor opacity controls, and any atom-group opacity
on either endpoint. Ordinary bond/atom traces get those opacities as cheap
replay restyles (``_style_trace_dicts``), so the shared geometry cache key
deliberately omits them. Stub traces cannot be restyled that way (their
opacity varies per piece and an endpoint at opacity 0 removes the stub), so
every input the stub builder reads must be part of the cache key.

The key is empty while the fade is off, and also when the scene itself can
never produce a stub (``periodic_fade_scene_eligible``: finite molecules,
cluster / asymmetric-unit views, scenes without a lattice or canonical bond
records). The fade is on by default, so without the scene gate every such
scene would lose the cheap opacity restyle on replay and rebuild its meshes
for a style input that cannot change its traces.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .periodic_fade import (
    periodic_fade_enabled,
    periodic_fade_outer_opacity,
    periodic_fade_scene_eligible,
)


def _opacity_token(value: Any) -> Any:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return repr(value)


def periodic_fade_cache_key(
    style: Mapping[str, Any] | None,
    scene: Mapping[str, Any] | None = None,
) -> tuple:
    """Hashable summary of every style input the stub trace builder reads.

    Covers the fade flag, the tip opacity, the two-endpoint opacity policy
    inputs (``disorder``, ``major_opacity``, ``minor_opacity``,
    ``force_minor_fade``), endpoint visibility (``show_hydrogen``,
    ``show_minor``), and the per-group atom opacity in ``atom_groups`` order.
    Group selectors/ids/visibility are already in the atom-group key. Raw
    values are keyed (absent stays ``None``) so the policy defaults live
    only in ``mat_viewer.disorder`` / ``periodic_fade``.

    With ``scene`` given, the key is empty when that scene cannot produce a
    stub for any style (see ``periodic_fade_scene_eligible``).
    """
    style = style or {}
    # Resolved switch: an unset fade on a strict cell is off (empty key).
    if not periodic_fade_enabled(style, scene):
        return ()
    if scene is not None and not periodic_fade_scene_eligible(scene):
        return ()
    atom_groups = style.get("atom_groups") or []
    return (
        True,
        periodic_fade_outer_opacity(style),
        repr(style.get("disorder")),
        _opacity_token(style.get("major_opacity")),
        _opacity_token(style.get("minor_opacity")),
        bool(style.get("force_minor_fade", False)),
        repr(style.get("show_hydrogen")),
        repr(style.get("show_minor")),
        tuple(
            _opacity_token(group.get("opacity"))
            for group in atom_groups
            if isinstance(group, Mapping)
        ),
    )


__all__ = ["periodic_fade_cache_key"]
