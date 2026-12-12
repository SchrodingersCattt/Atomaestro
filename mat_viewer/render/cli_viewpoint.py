"""``mat-vis render`` view-strategy flags and the default render direction.

The default camera of ``mat-vis render`` (static and HTML export) comes
from :func:`mat_viewer.viewpoint.recommend.recommend_view` with the
``render`` entry. Its default is unchanged: the largest-face normal for a
structure and the content direction for an isosurface. ``--view-strategy``
selects another strategy; ``--view-weights`` reaches the occlusion scorer
only together with ``--view-strategy occlusion`` or ``auto``. Explicit
``--camera-position``, ``--view-direction`` and ``--camera-axis`` are not
touched by any of this.
"""

from __future__ import annotations

import argparse
import json
import math
from typing import Any

RENDER_VIEW_STRATEGIES = ("occlusion", "largest_face", "content_pca", "auto")
_WEIGHTED_STRATEGIES = ("occlusion", "auto")
_EXPLICIT_CAMERA_FLAGS = (
    ("camera_position", "--camera-position"),
    ("view_direction", "--view-direction"),
    ("camera_axis", "--camera-axis"),
    ("hkl", "--hkl"),
)


def add_view_strategy_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--view-strategy",
        choices=RENDER_VIEW_STRATEGIES,
        default=None,
        help=(
            "Default-camera strategy when no explicit camera flag is given: "
            "occlusion (projected-overlap scorer), largest_face, content_pca "
            "(isosurface content), or auto (records its choice). Default: "
            "largest_face, or content_pca for an isosurface. A strategy other "
            "than largest_face uses the general renderer."
        ),
    )


def _explicit_camera_flag(args: argparse.Namespace) -> str | None:
    for dest, flag in _EXPLICIT_CAMERA_FLAGS:
        if getattr(args, dest, None) is not None:
            return flag
    return None


def parse_view_weights(text: str) -> dict[str, float]:
    """Validate ``--view-weights`` JSON against the scorer's weight keys."""
    from ..viewpoint import VIEW_SCORE_WEIGHTS

    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"--view-weights must be a JSON object: {exc.msg}") from exc
    if not isinstance(value, dict) or not value:
        raise ValueError("--view-weights must be a non-empty JSON object")
    known = set(VIEW_SCORE_WEIGHTS["default"])
    unknown = sorted(str(key) for key in value if key not in known)
    if unknown:
        raise ValueError(
            f"--view-weights has unknown keys {unknown}; known keys: {sorted(known)}"
        )
    weights: dict[str, float] = {}
    for key, raw in value.items():
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise ValueError(f"--view-weights {key} must be a number")
        if not math.isfinite(float(raw)):
            raise ValueError(f"--view-weights {key} must be finite")
        weights[str(key)] = float(raw)
    return weights


def validate_view_strategy(args: argparse.Namespace) -> None:
    """Reject combinations the render camera cannot honour."""
    strategy = getattr(args, "view_strategy", None)
    weights_text = getattr(args, "view_weights", None)
    explicit = _explicit_camera_flag(args)
    if strategy is not None and explicit is not None:
        raise ValueError(
            f"--view-strategy cannot be combined with {explicit}; the explicit "
            "camera already fixes the direction"
        )
    if weights_text is not None:
        if strategy not in _WEIGHTED_STRATEGIES:
            raise ValueError(
                "--view-weights tunes the occlusion scorer; pass it with "
                "--view-strategy occlusion or --view-strategy auto"
            )
        parse_view_weights(weights_text)
    if strategy not in (None, "largest_face"):
        renderer = getattr(args, "renderer", None)
        if renderer == "batch":
            raise ValueError(
                f"--view-strategy {strategy} is applied by the general renderer; "
                "--renderer batch always uses the largest-face camera"
            )
        if renderer == "auto":
            # The batch renderer has its own camera path; keep the request.
            args.renderer = "general"


def camera_request_fields(args: argparse.Namespace) -> dict[str, Any]:
    """``--check --json`` camera-request fields for the view strategy."""
    strategy = getattr(args, "view_strategy", None)
    axis = getattr(args, "camera_axis", None)
    weights_text = getattr(args, "view_weights", None)
    if axis:
        axis_label = axis
    elif strategy == "auto":
        axis_label = "auto"
    elif strategy and strategy != "largest_face":
        axis_label = f"auto_{strategy}"
    else:
        axis_label = "auto_largest_face"
    return {
        "axis": axis_label,
        "view_strategy": strategy or "default",
        "view_weights": parse_view_weights(weights_text) if weights_text else None,
    }


def render_view_recommendation(bundle, args: argparse.Namespace, *, matrix, fit_mode, orientation_cloud):
    """Default render direction from the shared recommendation entry."""
    from ..viewpoint import recommend as viewpoint_recommend

    has_content = (
        fit_mode == "isosurface_content"
        and orientation_cloud is not None
        and len(orientation_cloud) > 0
    )
    strategy = getattr(args, "view_strategy", None)
    weights_text = getattr(args, "view_weights", None)
    scores_atoms = strategy in _WEIGHTED_STRATEGIES
    return viewpoint_recommend.recommend_view(
        list(getattr(bundle, "raw_atoms", None) or []) if scores_atoms else None,
        matrix,
        getattr(bundle, "cell", None),
        strategy=strategy,
        entry="render",
        compound_name=getattr(bundle, "name", None),
        weights=parse_view_weights(weights_text) if weights_text else None,
        molcrys_analysis=getattr(bundle, "molcrys_analysis", None),
        content_points=orientation_cloud if has_content else None,
    )


def note_viewpoint(args: argparse.Namespace, recommendation=None, *, explicit=None) -> None:
    """Attach the direction source to the ``camera_fit`` receipt record."""
    if recommendation is not None:
        payload = recommendation.to_dict()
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
    "RENDER_VIEW_STRATEGIES",
    "add_view_strategy_arguments",
    "camera_request_fields",
    "note_viewpoint",
    "parse_view_weights",
    "render_view_recommendation",
    "validate_view_strategy",
]
