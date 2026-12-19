"""Initial camera direction for a newly loaded bundle.

A preset camera or ``view_direction`` is an explicit choice and is kept as
is. Otherwise the direction comes from
:func:`mat_viewer.viewpoint.recommend.recommend_view`, with the strategy
named by ``view_strategy`` (default ``axis_tilt``). Catalog, browser upload
and ``mat-vis serve --cif`` loads therefore share one function with
``mat-vis render``.

A loader has the lattice but no render plan yet, so ``axis_tilt`` cannot
score the candidates here: it returns the lattice default (the largest-face
axis, the fixed vertical convention and the constant tilt) and reports
``selection: lattice_only``. ``mat-vis render`` scores the candidates on the
drawn set.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

import numpy as np

from ..legacy import crystal_scene as legacy_scene
from ..viewpoint import recommend as viewpoint_recommend
from .core import _upload_preset_view


def preset_view(name: str, preset: Optional[Dict[str, Any]], *, source: str):
    """Preset ``(direction, up)`` for ``name``, or ``None``.

    Catalog entries match the name exactly and default ``up`` to ``+y``.
    Other sources also match the name stem (``upload_3`` uses ``upload``)
    and default ``up`` to ``+z``. Only presets the caller supplies match.
    """
    if source != "catalog":
        return _upload_preset_view(name, preset)
    entry = legacy_scene._structure_entry(preset or {}, name)
    camera = entry.get("camera", {})
    if camera.get("position") and camera.get("focal_point") and camera.get("up"):
        return legacy_scene.scene_from_camera(
            camera["position"], camera["focal_point"], camera["up"]
        )
    if entry.get("view_direction"):
        up = entry.get("up", [0.0, 1.0, 0.0])
        return np.array(entry["view_direction"], dtype=float), np.array(up, dtype=float)
    return None


def resolve_initial_view(
    *,
    name: str,
    source: str,
    M,
    preset: Optional[Dict[str, Any]],
    view_strategy: Optional[str] = None,
):
    """Return a ``ViewRecommendation`` for a bundle about to be built."""
    explicit = preset_view(name, preset, source=source)
    if explicit is not None:
        direction, up = explicit
        return viewpoint_recommend.explicit_view(
            direction, up, entry=source, origin="preset"
        )
    return viewpoint_recommend.recommend_view(
        None,
        M,
        strategy=view_strategy,
        entry=source,
    )


__all__ = ["preset_view", "resolve_initial_view"]
