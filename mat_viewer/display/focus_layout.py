"""Compose manifested molecular drawings with the existing camera and projection contracts."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, replace
from math import floor, isfinite, log10

import numpy as np

from mat_viewer.render import (
    CameraSpec,
    LinePrimitive,
    TextPrimitive,
    projection_payload,
)
from mat_viewer.render.camera import CameraTransform
from mat_viewer.render.compass_overlay import (
    lattice_compass_layout,
    lattice_compass_metadata,
)
from mat_viewer.render.overlay.vectors import vector_primitives
from mat_viewer.render.primitive_extent import primitives_axis_bounds
from mat_viewer.render.publication_assets import fit_camera_to_primitives

_RIGID_TOL = 1e-8
_KEY_SIZE = 160
_MIN_BAR_PANEL = 128


def _register(primitives, info, matrix):
    """Move all right-hand geometry, including the CPU analytic raster fields."""
    transform = np.asarray(matrix, dtype=float)
    if transform.shape != (4, 4) or not np.isfinite(transform).all():
        raise ValueError("registration must be a finite homogeneous 4x4 matrix")
    rotation = transform[:3, :3]
    if (
        not np.allclose(transform[3], [0, 0, 0, 1], atol=_RIGID_TOL, rtol=0)
        or not np.allclose(rotation.T @ rotation, np.eye(3), atol=_RIGID_TOL, rtol=0)
        or np.linalg.det(rotation) <= 0
    ):
        raise ValueError("registration must be a proper rigid transform")

    def move(points):
        return np.asarray(points) @ rotation.T + transform[:3, 3]

    info["registration"] = transform.tolist()
    info["lattice_A"] = (np.asarray(info["lattice_A"]) @ rotation.T).tolist()
    for anchor in info["anchors"].values():
        anchor["source_world_A"] = anchor["world_A"]
        anchor["world_A"] = move(anchor["world_A"]).tolist()
    moved = []
    for p in primitives:
        if isinstance(p, LinePrimitive):
            moved.append(replace(p, segments=move(p.segments)))
        elif isinstance(p, TextPrimitive):
            moved.append(replace(p, position=move(p.position)))
        else:
            meta = dict(p.metadata)
            for field in ("_raster_center", "_raster_start", "_raster_end"):
                if field in meta:
                    meta[field] = move(meta[field]).tolist()
            if "_raster_axes" in meta:
                meta["_raster_axes"] = (
                    (rotation @ np.reshape(meta["_raster_axes"], (3, 3)))
                    .ravel()
                    .tolist()
                )
            moved.append(
                replace(
                    p,
                    vertices=move(p.vertices),
                    vertex_normals=None
                    if p.vertex_normals is None
                    else p.vertex_normals @ rotation.T,
                    metadata=meta,
                )
            )
    return tuple(moved)


def _arrows(details, pairs):
    records = []
    for index, (a, b) in enumerate(pairs):
        start = details[0]["anchors"][a]["world_A"]
        end = details[1]["anchors"][b]["world_A"]
        records.append(
            {
                "id": str(index),
                "origin": start,
                "end": end,
                "metadata": {
                    "instances": [a, b],
                    "displacement_A": np.subtract(end, start).tolist(),
                },
            }
        )
    vectors = vector_primitives(
        [
            {
                "id": "displacements",
                "magnitude_mode": "absolute",
                "zero_policy": "skip",
                "arrows": records,
            }
        ]
    )
    return tuple(vectors), records


def _fit(camera, geometry, required, width, height, padding):
    # Invisible context must not change the crop when toggling a fade.
    support = [p if p.rgba[3] else replace(p, rgba=(*p.rgba[:3], 1)) for p in geometry]
    full = fit_camera_to_primitives(camera, support, width=width, height=height)
    if required is None:
        return full
    local = fit_camera_to_primitives(camera, required, width=width, height=height)
    # Recenter in the image plane only. Preserve depth coverage of the whole scene.
    forward = CameraTransform(full, width, height).forward
    delta = np.subtract(local.target, full.target)
    shift = delta - forward * (delta @ forward)
    return replace(
        full,
        target=np.asarray(full.target) + shift,
        position=np.asarray(full.position) + shift,
        ortho_scale=local.ortho_scale + padding * max(1, height / width),
    )


def _required(info, extra):
    anchors = info["anchors"]
    if not isinstance(extra, (list, tuple)) or any(
        not isinstance(k, str) or k not in anchors for k in extra
    ):
        raise ValueError("stale required context instance")
    copies = {(anchors[k]["molecule_index"], anchors[k]["copy_shift"]) for k in extra}
    return {
        key
        for key, a in anchors.items()
        if a["molecule_index"] in info["focus"]["molecule_indices"]
        or (a["molecule_index"], a["copy_shift"]) in copies
    }


def _scale_length(target):
    """Choose the longest 1/2/5 bar that fits the physical budget."""
    if not isfinite(target) or target <= 0:
        raise ValueError("scale bar target must be finite and positive")
    exponent = floor(log10(target))
    # At decade boundaries the rounded budget and log10 may disagree in either
    # direction. Compare the neighboring decimal ticks as floats as well.
    ticks = (
        float(f"{n}e{power}")
        for power in (exponent - 1, exponent, exponent + 1)
        for n in (1, 2, 5)
    )
    return max(tick for tick in ticks if 0 < tick <= target)


def _scale_bar(view, width, height):
    if min(width, height) < _MIN_BAR_PANEL:
        raise ValueError("scale bars require at least 128 px on each panel axis")
    transform = CameraTransform(view.camera, width, height)
    unit = 2 * view.camera.ortho_scale / height
    length = _scale_length(width * unit / 4)
    origin = np.array(view.camera.target) + unit * (
        (16 - width / 2) * transform.right + (16 - height / 2) * transform.up
    )
    end = origin + length * transform.right
    meta = {"kind": "scale_bar", "length_A": length}
    line = LinePrimitive(
        "scale:line", [[origin, end]], width_px=3, depth_test=False, metadata=meta
    )
    label = TextPrimitive(
        "scale:label",
        origin,
        f"{length:g} Å",
        offset_px=(0, -7),
        depth_test=False,
        metadata=meta,
    )
    return replace(view, primitives=(*view.primitives, line, label))


def _project(plan, view, info, required, digest):
    projection = projection_payload(replace(plan, viewports=(view,)))
    projection["plan_sha256"] = digest
    width, height = projection["viewport_size_px"]
    offset = np.asarray(projection["viewport_offset_px"])
    transform = CameraTransform(view.camera, width, height)
    anchors = info["anchors"]
    points = transform.project_world([a["world_A"] for a in anchors.values()])
    for i, (key, anchor) in enumerate(anchors.items()):
        anchor["xy_px"] = (points.xy[i] + offset).tolist()
        anchor["in_view"] = bool(points.visible[i])
        anchor["required"] = key in required
        if key in required and not anchor["in_view"]:
            raise ValueError("crop excludes a required focus or context centre")
    axes = np.stack([transform.right, transform.up])
    support = [p for p in view.primitives if p.metadata.get("kind") != "scale_bar"]
    lower, upper = primitives_axis_bounds(support, axes)
    centre = axes @ view.camera.target
    low, high = (np.array([lower[0], upper[1]]), np.array([upper[0], lower[1]]))
    bounds = (np.array([low, high]) - centre) * [1, -1] * projection[
        "px_per_angstrom"
    ] + [width / 2, height / 2]
    projection["visible_bounds_px"] = (
        np.clip(bounds, [0, 0], [width, height]) + offset
    ).tolist()
    projection["viewport_bounds_px"] = [
        offset.tolist(),
        (offset + [width, height]).tolist(),
    ]
    for p in view.primitives:
        if p.semantic_id == "scale:line":
            projection["scale_bar"] = {
                "length_A": p.metadata["length_A"],
                "endpoints_px": (
                    transform.project_world(p.segments[0]).xy + offset
                ).tolist(),
            }
    compass = lattice_compass_metadata(info["lattice_A"])
    key = lattice_compass_layout(
        {"lattice_compass": compass}, view, _KEY_SIZE, _KEY_SIZE
    )
    info["direction_key"] = {
        "size_px": _KEY_SIZE,
        "axes": [asdict(axis) for axis in key],
    }
    for field in ("camera", "image_size_px", "px_per_angstrom"):
        info.pop(field, None)
    info.update(viewport=view.semantic_id, projection=projection)


def compose_views(
    plans,
    details,
    *,
    mode,
    pairs,
    pair_scope,
    registration,
    displacements,
    local,
    include,
    detail_direction,
    padding_A,
    scale_bars,
    moving_alpha,
):
    """Fit one camera per independent frame, preserving every manifested primitive."""
    if not np.isfinite(padding_A) or padding_A < 0:
        raise ValueError("padding_A must be finite and nonnegative")
    if not 0 < moving_alpha <= 1:
        raise ValueError("moving_alpha must be in (0,1]")
    first = plans[0]
    width, height = first.width, first.height
    sets = [p.primitives for p in plans]
    if registration is not None:
        sets[1] = _register(sets[1], details[1], registration)
    if include and (
        not isinstance(include, (list, tuple)) or len(include) != len(plans)
    ):
        raise ValueError("include needs an instance list per input")
    required = [
        _required(info, include[i] if include else []) for i, info in enumerate(details)
    ]
    selected = []
    for primitives, keys in zip(sets, required, strict=True):
        for p in primitives:
            if keys.intersection(p.metadata.get("instances", ())):
                if p.rgba[3] == 0:
                    raise ValueError("required geometry is transparent")
                selected.append(p)
    vectors, records = _arrows(details, pairs) if displacements else ((), [])
    all_geometry = sum(sets, ()) + vectors
    fit = (*selected, *vectors) if local and mode != "detail" else None
    camera = _fit(first.camera, all_geometry, fit, width, height, padding_A)
    template = first.viewports[0]
    if mode == "overlay":
        merged = tuple(
            replace(
                p,
                semantic_id=f"{side}:{p.semantic_id}",
                metadata={**p.metadata, "state": side},
                rgba=(*p.rgba[:3], p.rgba[3] * (moving_alpha if side else 1)),
            )
            for side, items in enumerate(sets)
            for p in items
        )
        views = [
            replace(
                template,
                semantic_id="overlay",
                primitives=merged + vectors,
                camera=camera,
            )
        ]
    elif mode == "detail":
        direction = (
            first.camera
            if detail_direction is None
            else CameraSpec.looking_along(detail_direction)
        )
        detail = _fit(direction, all_geometry, selected, width, height, padding_A)
        views = [
            replace(template, semantic_id="overview", camera=camera),
            replace(template, semantic_id="detail", camera=detail),
        ]
        details.append(deepcopy(details[0]))
        required.append(required[0])
    else:
        views = [
            replace(template, semantic_id=name, camera=camera, primitives=primitives)
            for name, primitives in zip(
                ("left", "right") if pairs else ("single",), sets, strict=True
            )
        ]
    if len(views) == 2:
        views = [replace(v, rect=(i / 2, 0, 0.5, 1)) for i, v in enumerate(views)]
    if scale_bars:
        views = [_scale_bar(v, width, height) for v in views]
    shared = {
        k: v
        for k, v in first.metadata.items()
        if k
        in (
            "scale",
            "shading",
            "requested_backend",
            "lighting",
            "representation",
            "ortep_adp",
        )
    }
    shared.update(
        mode=mode,
        panels=[dict(p.metadata) for p in plans],
        revisions=[d["structure_fingerprint"] for d in details[: len(plans)]],
        pairs=pairs,
        pair_scope=pair_scope if pairs else None,
    )
    plan = replace(
        first,
        width=width * len(views),
        viewports=tuple(views),
        metadata=shared,
        warnings=tuple(dict.fromkeys(w for p in plans for w in p.warnings)),
    )
    digest = plan.fingerprint()
    for i, info in enumerate(details):
        view = views[0] if mode == "overlay" else views[i]
        crop = local if mode != "detail" else i == 1
        _project(
            plan, view, info, required[i] if crop else set(info["anchors"]), digest
        )
    for row in records:
        a, b = row["metadata"]["instances"]
        row["endpoints_px"] = [
            details[0]["anchors"][a]["xy_px"],
            details[1]["anchors"][b]["xy_px"],
        ]
    return plan, {
        "mode": mode,
        "plan_sha256": digest,
        "pairs": pairs,
        "pair_scope": shared["pair_scope"],
        "panels": details,
        "displacements": records,
        "warnings": plan.warnings,
    }
