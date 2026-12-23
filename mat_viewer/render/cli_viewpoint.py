"""``mat-vis render`` view flags and the default render direction.

The default camera of ``mat-vis render`` (static and HTML export) comes from
:func:`mat_viewer.viewpoint.recommend.recommend_view` with the ``render``
entry, scored on the scene as it will be drawn (plus the cell edges of a
periodic crystal when its box is hidden):

* a scene with a cell uses ``axis_tilt``: a lattice axis with a real lattice
  vector vertical and a constant 2 degree yaw and pitch, the axis and sense
  chosen from the 12 candidates;
* a finite molecule uses ``molecule``;
* an isosurface keeps its content direction (``content_pca``).

``--view-strategy axis_search`` opts into the free search over axis, sense,
vertical, yaw and pitch. Explicit ``--camera-axis`` (with optional
``--yaw``, ``--pitch``, ``--vertical``), ``--camera-position`` and
``--view-direction`` always win and are never replaced by a recommendation.
"""

from __future__ import annotations

import argparse
from dataclasses import replace
import math
from typing import Any

import numpy as np

from ..math.rotation import REAL_AXIS_KEYS, canonical_axis
from ..viewpoint.recommend import DEFAULT_VIEW_STRATEGY, VIEW_STRATEGIES
from .geometry import unit_cell_primitive

RENDER_VIEW_STRATEGIES = VIEW_STRATEGIES
_EXPLICIT_CAMERA_FLAGS = (
    ("camera_position", "--camera-position"),
    ("view_direction", "--view-direction"),
    ("camera_axis", "--camera-axis"),
    ("hkl", "--hkl"),
)
_AXIS_ONLY_FLAGS = (
    ("yaw", "--yaw"),
    ("pitch", "--pitch"),
    ("vertical", "--vertical"),
)


class CameraAxisAction(argparse.Action):
    """``--camera-axis [+|-]AXIS``: store the axis and its sense separately."""

    def __call__(self, parser, namespace, values, option_string=None):
        text = str(values).strip()
        sense = 1
        if text[:1] in "+-" and len(text) > 1:
            sense = -1 if text[0] == "-" else 1
            text = text[1:]
        try:
            axis = canonical_axis(text)
        except ValueError as exc:
            raise argparse.ArgumentError(self, str(exc)) from exc
        setattr(namespace, self.dest, axis)
        namespace.camera_sense = sense


def add_view_strategy_arguments(parser: argparse.ArgumentParser) -> None:
    parser.set_defaults(camera_sense=1)
    parser.add_argument(
        "--view-strategy",
        choices=RENDER_VIEW_STRATEGIES,
        default=None,
        help=(
            "Default-camera strategy when no explicit camera flag is given. "
            f"{DEFAULT_VIEW_STRATEGY} (the default for a scene with a cell): a "
            "lattice axis with a real lattice vector vertical and a constant "
            "2 degree yaw and pitch; the axis and sense are chosen by scoring "
            "the 12 candidates as drawn. axis_search: opt-in search over "
            "axis, sense, vertical, yaw and pitch (slower; the result is "
            "always nameable as axis, sense, vertical, yaw, pitch). "
            "largest_face: the exact normal of the largest lattice face. "
            "molecule: the default for a finite molecule. content_pca: the "
            "default for an isosurface. A strategy other than the default "
            "uses the general renderer."
        ),
    )
    parser.add_argument(
        "--view-tilt-weight",
        type=float,
        default=None,
        metavar="LAMBDA",
        help=(
            "With --view-strategy axis_search: weight of the tilt penalty "
            "(score + LAMBDA * tilt / 5 deg; default 0.1, 0 allows any "
            "tilt)."
        ),
    )
    parser.add_argument(
        "--yaw",
        type=float,
        default=None,
        metavar="DEG",
        help=(
            "With --camera-axis: rotate the camera about the vertical "
            "lattice vector (positive moves it toward screen-right). "
            "Default 0: the exact axis view."
        ),
    )
    parser.add_argument(
        "--pitch",
        type=float,
        default=None,
        metavar="DEG",
        help=(
            "With --camera-axis: rotate the camera about the yawed "
            "screen-right (positive moves it up). Default 0."
        ),
    )
    parser.add_argument(
        "--vertical",
        choices=REAL_AXIS_KEYS,
        default=None,
        help=(
            "With --camera-axis: the real lattice vector that stands "
            "vertical on screen (default: c for a, b, a*, b*; b for c, c*). "
            "A vertical within 30 degrees of the axis is rejected."
        ),
    )


def _explicit_camera_flag(args: argparse.Namespace) -> str | None:
    for dest, flag in _EXPLICIT_CAMERA_FLAGS:
        if getattr(args, dest, None) is not None:
            return flag
    return None


def validate_view_strategy(args: argparse.Namespace) -> None:
    """Reject combinations the render camera cannot honour."""
    strategy = getattr(args, "view_strategy", None)
    explicit = _explicit_camera_flag(args)
    if strategy is not None and explicit is not None:
        raise ValueError(
            f"--view-strategy cannot be combined with {explicit}; the explicit "
            "camera already fixes the direction"
        )
    if getattr(args, "camera_axis", None) is None:
        for dest, flag in _AXIS_ONLY_FLAGS:
            if getattr(args, dest, None) is not None:
                raise ValueError(f"{flag} needs --camera-axis")
    for dest, flag in (("yaw", "--yaw"), ("pitch", "--pitch")):
        value = getattr(args, dest, None)
        if value is not None and not math.isfinite(value):
            raise ValueError(f"{flag} must be a finite angle in degrees")
    weight = getattr(args, "view_tilt_weight", None)
    if weight is not None:
        if strategy != "axis_search":
            raise ValueError("--view-tilt-weight needs --view-strategy axis_search")
        if not math.isfinite(weight) or weight < 0.0:
            raise ValueError("--view-tilt-weight must be finite and non-negative")
    if strategy is not None:
        renderer = getattr(args, "renderer", None)
        if renderer == "batch":
            raise ValueError(
                f"--view-strategy {strategy} is applied by the general renderer; "
                "--renderer batch always uses the largest-face axis with the "
                "default tilt"
            )
        if renderer == "auto":
            # The batch renderer has its own camera path; keep the request.
            args.renderer = "general"


def camera_request_fields(args: argparse.Namespace) -> dict[str, Any]:
    """``--check --json`` camera-request fields for the view strategy."""
    strategy = getattr(args, "view_strategy", None)
    axis = getattr(args, "camera_axis", None)
    if axis:
        sense = "-" if getattr(args, "camera_sense", 1) < 0 else "+"
        axis_label = f"{sense}{axis}"
    else:
        axis_label = f"auto_{strategy or DEFAULT_VIEW_STRATEGY}"
    return {
        "axis": axis_label,
        "view_strategy": strategy or "default",
        "view_tilt_weight": getattr(args, "view_tilt_weight", None),
        "yaw": getattr(args, "yaw", None),
        "pitch": getattr(args, "pitch", None),
        "vertical": getattr(args, "vertical", None),
    }


def explicit_axis_recommendation(matrix, args: argparse.Namespace):
    """``--camera-axis`` (with optional yaw, pitch, vertical) as a view.

    Alone it is the exact axis view (zero tilt) with the real-vector
    vertical. An inadmissible vertical raises ``ValueError``.
    """
    from ..viewpoint import recommend as viewpoint_recommend
    from ..viewpoint.axis_tilt import explicit_parameters

    parameters = explicit_parameters(
        matrix,
        args.camera_axis,
        sense=getattr(args, "camera_sense", 1),
        vertical=getattr(args, "vertical", None),
        yaw=getattr(args, "yaw", None) or 0.0,
        pitch=getattr(args, "pitch", None) or 0.0,
    )
    return viewpoint_recommend.view_from_parameters(
        matrix, parameters, strategy="explicit", entry="render"
    )


def render_view_recommendation(
    args: argparse.Namespace, *, matrix, drawn, has_cell: bool, content_points, aspect: float
):
    """Default render direction from the shared recommendation entry.

    A periodic crystal is scored with its cell edges whether or not the box is
    drawn, so hiding the box never turns the structure.
    """
    from ..viewpoint import recommend as viewpoint_recommend

    if has_cell and drawn is not None and not drawn.has_cell:
        edges = unit_cell_primitive("unit-cell", matrix).segments
        drawn = replace(drawn, cell_edges=np.asarray(edges, dtype=float).reshape(-1, 2, 3))

    has_content = content_points is not None and len(content_points) > 0
    return viewpoint_recommend.recommend_view(
        drawn,
        matrix if has_cell else None,
        strategy=getattr(args, "view_strategy", None),
        entry="render",
        has_cell=has_cell,
        tilt_weight=getattr(args, "view_tilt_weight", None),
        content_points=content_points if has_content else None,
        aspect=aspect,
    )


def note_viewpoint(args: argparse.Namespace, recommendation=None, *, explicit=None) -> None:
    """Attach the direction source to the ``camera_fit`` receipt record."""
    if recommendation is not None:
        payload = recommendation.to_dict()
        if explicit is not None:
            payload["flag"] = explicit
    else:
        payload = {"strategy": "explicit", "requested_strategy": "explicit", "flag": explicit}
    try:
        args.view_recommendation = payload
    except AttributeError:
        return
    record = getattr(args, "camera_fit_record", None)
    if isinstance(record, dict):
        record["viewpoint"] = payload


__all__ = [
    "CameraAxisAction",
    "RENDER_VIEW_STRATEGIES",
    "add_view_strategy_arguments",
    "camera_request_fields",
    "explicit_axis_recommendation",
    "note_viewpoint",
    "render_view_recommendation",
    "validate_view_strategy",
]
