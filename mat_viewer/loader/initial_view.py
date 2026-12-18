"""Initial camera direction for a newly loaded bundle.

A preset camera or ``view_direction`` is an explicit choice and is kept as
is. Otherwise the direction comes from
:func:`mat_viewer.viewpoint.recommend.recommend_view`, with the strategy
named by ``view_strategy`` or the source's default
(``mat_viewer.viewpoint.ENTRY_DEFAULT_STRATEGIES``). Catalog, browser
upload and ``mat-vis serve --cif`` loads therefore share one function.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

import numpy as np

from ..legacy import crystal_scene as legacy_scene
from ..viewpoint import recommend as viewpoint_recommend
from .core import _UPLOAD_DEFAULT_UP, _UPLOAD_DEFAULT_VIEW_DIR, _upload_preset_view


def preset_view(name: str, preset: Optional[Dict[str, Any]], *, source: str):
    """Preset ``(direction, up)`` for ``name``, or ``None``.

    Catalog entries match the name exactly and default ``up`` to ``+y``.
    Other sources also match the name stem (``name_3`` uses ``name``) and
    default ``up`` to ``+z``. Both rules are unchanged from before the
    shared recommendation.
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
    raw_atoms,
    M,
    cell,
    preset: Optional[Dict[str, Any]],
    view_weights: Optional[Dict[str, float]] = None,
    view_strategy: Optional[str] = None,
    molcrys_analysis=None,
):
    """Return a ``ViewRecommendation`` for a bundle about to be built."""
    explicit = preset_view(name, preset, source=source)
    if explicit is not None:
        direction, up = explicit
        return viewpoint_recommend.explicit_view(
            direction, up, entry=source, origin="preset"
        )
    return viewpoint_recommend.recommend_view(
        raw_atoms,
        M,
        cell,
        strategy=view_strategy,
        entry=source,
        compound_name=name,
        weights=view_weights,
        molcrys_analysis=molcrys_analysis,
        fixed_direction=_UPLOAD_DEFAULT_VIEW_DIR,
        fixed_up=_UPLOAD_DEFAULT_UP,
    )


__all__ = ["preset_view", "resolve_initial_view"]
