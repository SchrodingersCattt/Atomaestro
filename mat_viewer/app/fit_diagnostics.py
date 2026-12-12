"""Debug records for the geometry consumed by a live Fit action."""

from __future__ import annotations

import logging
from collections import Counter

import numpy as np

from ..render.radius import display_atom_radii
from ..render.screen_projection import (
    DEFAULT_FIT_HEIGHT,
    DEFAULT_FIT_WIDTH,
    _viewport_length,
    project_gl3d_pixels,
)
from ..render.viewport import _visible_atoms

logger = logging.getLogger(__name__)


def _bounds(points):
    array = np.asarray(points, dtype=float)
    if not array.size:
        return None
    return [array.min(axis=0).tolist(), array.max(axis=0).tolist()]


def fit_trace() -> dict | None:
    return {} if logger.isEnabledFor(logging.DEBUG) else None


def record_fit_geometry(trace, state, scene, style, viewport, branch, ranges, aspect, points, fitted, scale, payload):
    """Record the data box and final projection at the actual Fit."""
    # A library Fit can run without the optional web dependencies.
    try:
        from flask import has_request_context
        http_request = has_request_context()
    except ImportError:
        http_request = False
    width = _viewport_length(payload.get("width"), DEFAULT_FIT_WIDTH)
    height = _viewport_length(payload.get("height"), DEFAULT_FIT_HEIGHT)
    atoms = _visible_atoms(scene, style)
    radii = display_atom_radii(atoms, style)
    final_aspect = {key: value * scale for key, value in aspect.items()} if aspect else None
    projected = project_gl3d_pixels(
        points, camera=fitted, ranges=ranges, aspectratio=final_aspect,
        width=width, height=height, projection=style.get("projection"),
    )
    record = {
        "scene_id": state.get("scene_id"),
        "request": "http" if http_request else "in_process",
        "geometry_version": state.get("geometry_version"),
        "display_options": state.get("display_options"),
        "display_mode": state.get("display_mode"),
        "show_unit_cell": bool(style.get("show_unit_cell")),
        "projection": style.get("projection"),
        "input_camera": style.get("camera"),
        "camera": fitted,
        "cell_lattice_A": np.asarray(scene["M"]).tolist() if scene.get("M") is not None else None,
        "atom_centers_A": _bounds([atom["cart"] for atom in atoms]),
        "atom_radius_range_A": [float(radii.min()), float(radii.max())] if len(radii) else None,
        "atom_count": len(atoms),
        "representation": style.get("style"),
        "atom_scale": style.get("atom_scale"),
        "bond_radius_A": style.get("bond_radius"),
        "display_bond_roles": dict(Counter(b.get("role") for b in scene.get("bonds", []))),
        "viewport": trace,
        "viewport_ranges_A": viewport.ranges,
        "aspectratio": dict(aspect) if aspect else None,
        "range_branch": branch,
        "fit_ranges_A": ranges,
        "target_bounds_A": _bounds(points),
        "aspect_scale": float(scale),
        "target_bounds_px": _bounds(projected),
        "plot_size_px": [width, height],
        "visible_height_px": min(_viewport_length(payload.get("visible_height"), height), height),
    }
    logger.debug("Fit geometry %s", record, extra={"fit_geometry": record})


def record_camera_write(scene_id, before, after, *, fenced):
    """Record one committed camera write next to the Fit records.

    ``fenced`` is a browser orbit/pan/zoom commit (revision and generation
    compare-and-set); other writers are commands, REST posts and refits. A Fit
    whose pose is replaced by a later write at the same revision shows here.
    """
    if not logger.isEnabledFor(logging.DEBUG):
        return

    def pose(state):
        camera = state.get("camera") if isinstance(state.get("camera"), dict) else {}
        return {key: camera.get(key) for key in ("eye", "center", "up")}

    record = {
        "operation": "camera_write",
        "scene_id": scene_id,
        "fenced": bool(fenced),
        "camera_revision_before": before.get("camera_revision"),
        "camera_revision_after": after.get("camera_revision"),
        "camera_before": pose(before),
        "camera_after": pose(after),
        "projection": after.get("projection"),
        "aspect_scale_after": after.get("camera_aspect_scale"),
    }
    logger.debug("Camera write %s", record, extra={"camera_write": record})
