"""Initial camera direction for a newly loaded bundle.

A preset camera or ``view_direction`` is an explicit choice and is kept as
is. Otherwise the direction comes from
:func:`mat_viewer.viewpoint.recommend.recommend_view`, with the strategy
named by ``view_strategy`` (default ``axis_tilt``). Catalog, browser upload
and ``mat-vis serve --cif`` loads therefore share one function with
``mat-vis render``.

The view is chosen in two passes. The bundle is first assembled with the
lattice default from ``resolve_initial_view``: the largest-face axis, the
fixed vertical convention and the constant tilt, reported as
``selection: lattice_only`` because no render plan exists yet.
:func:`refine_initial_view` then scores the 12 candidates on the bundle's
own initial plan, with the cell edges of a periodic crystal (drawn or not, as
in ``mat-vis render``), and the bundle is assembled again only if the
view changed. Preset and explicit views are kept, scenes above ``LARGE_SCENE_ATOMS``
drawn atoms take the unscored large-scene path, and cube-data scenes are skipped.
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


def refine_initial_view(bundle, recommendation, *, entry: str, view_strategy: Optional[str] = None):
    """Score the default view on the bundle's initial drawn set.

    A loader has the lattice but no plan while the bundle is being built, so
    the first pass uses the lattice default. With the bundle in hand the
    default is scored on what the initial display state draws, with the same
    function and the same plan as ``mat-vis render``. Returns the new
    recommendation, or ``None`` when the view is explicit (preset), is not the
    default strategy, or did not change.
    """
    if recommendation.selection != "lattice_only" or recommendation.strategy != "axis_tilt":
        return None
    from ..structure.inspect import scene_is_nonperiodic
    from ..viewpoint import drawn_from_plan
    from ..render.planning import prepare_render

    scene = bundle.scene
    if scene.get("cube_data") is not None:
        # A cube scene draws its isosurface lazily; its view comes from the
        # content (content_pca) in the renderer, not from the atoms alone.
        return None
    plan = prepare_render(
        bundle,
        view={"display": str(scene.get("display_mode") or "formula_unit")},
        render={
            # Scored with the cell edges of a periodic crystal, drawn or not.
            "show_cell": not scene_is_nonperiodic(scene),
            "show_hydrogen": bool(scene.get("show_hydrogen", True)),
            "representation": "ball_stick",
        },
    )
    scored = viewpoint_recommend.recommend_view(
        drawn_from_plan(plan), bundle.M, strategy=view_strategy, entry=entry
    )
    same = np.allclose(scored.direction, recommendation.direction, atol=1e-12) and np.allclose(
        scored.up, recommendation.up, atol=1e-12
    )
    if same and scored.selection == recommendation.selection:
        return None
    return scored


__all__ = ["preset_view", "refine_initial_view", "resolve_initial_view"]
