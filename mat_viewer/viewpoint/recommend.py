"""One entry point for the initial camera direction.

Every entry (``mat-vis render``, the HTML export, ``serve``, the standalone
WebGL viewer, the TUI and the ``recommend`` camera action) obtains its default
view from :func:`recommend_view`. A view depends on geometry only: the
lattice, the drawn primitives and the cell edges.

``axis_tilt``
    The default for a scene with a cell. A lattice axis with a real lattice
    vector standing vertical, a constant 2 degree yaw and 2 degree pitch, and
    the axis and sense chosen by scoring the 12 candidates as drawn. See
    :mod:`mat_viewer.viewpoint.axis_tilt`.
``axis_search``
    Opt-in free search over axis, sense, vertical, yaw and pitch.
``largest_face``
    The normal of the largest lattice face, exact axis view (no tilt).
``molecule``
    The default for a scene without a cell: look along the smallest-variance
    principal axis of the drawn atoms.
``content_pca``
    The content-cloud direction used to frame isosurfaces.

An explicit direction or camera from a caller or preset is never replaced by
a recommendation. :data:`VIEWPOINT_DEFAULTS_VERSION` is bumped whenever a
default changes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

import numpy as np

from ..math.rotation import default_vertical, largest_face_camera_axis
from . import axis_tilt, raster
from .drawn import DrawnScene

VIEW_STRATEGIES = ("axis_tilt", "axis_search", "largest_face", "molecule", "content_pca")
DEFAULT_VIEW_STRATEGY = "axis_tilt"
VIEWPOINT_DEFAULTS_VERSION = 2


def default_view_strategy(
    *, has_cell: bool = True, has_content: bool = False
) -> str:
    """Default strategy: isosurface content, else axis_tilt (cell) or molecule."""
    if has_content:
        return "content_pca"
    return DEFAULT_VIEW_STRATEGY if has_cell else "molecule"


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if isinstance(value, np.ndarray):
        return [_plain(item) for item in value.tolist()]
    if isinstance(value, np.generic):
        return value.item()
    return value


@dataclass(frozen=True, eq=False)
class ViewRecommendation:
    """A camera direction plus the numbers that name and explain it."""

    direction: tuple[float, float, float]
    up: tuple[float, float, float]
    strategy: str
    requested_strategy: str
    entry: str | None = None
    defaults_version: int = VIEWPOINT_DEFAULTS_VERSION
    reason: str | None = None
    axis: str | None = None
    sense: str | None = None  # "+" or "-"
    vertical: str | None = None
    yaw: float | None = None
    pitch: float | None = None
    score: float | None = None
    terms: Mapping[str, float] = field(default_factory=dict)
    selection: str | None = None  # scored, search, large_scene, lattice or molecule
    reference_canvas: Mapping[str, Any] | None = None
    tilt_weight: float | None = None
    candidates_scored: int = 0
    best_score: float | None = None
    preference_margin: float | None = None
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe diagnostics for receipts and logs."""
        return {
            "direction": [float(v) for v in self.direction],
            "up": [float(v) for v in self.up],
            "strategy": self.strategy,
            "requested_strategy": self.requested_strategy,
            "entry": self.entry,
            "defaults_version": int(self.defaults_version),
            "reason": self.reason,
            "axis": self.axis,
            "sense": self.sense,
            "vertical": self.vertical,
            "yaw": self.yaw,
            "pitch": self.pitch,
            "score": None if self.score is None else float(self.score),
            "terms": _plain(self.terms),
            "selection": self.selection,
            "reference_canvas": _plain(self.reference_canvas),
            "tilt_weight": self.tilt_weight,
            "candidates_scored": int(self.candidates_scored),
            "best_score": self.best_score,
            "preference_margin": self.preference_margin,
            "warnings": list(self.warnings),
        }

    def camera_spec(
        self,
        *,
        target=(0.0, 0.0, 0.0),
        distance: float = 10.0,
        projection: str = "orthographic",
        ortho_scale: float = 5.0,
        fov_y_deg: float = 45.0,
        near: float = 0.01,
        far: float = 10_000.0,
    ):
        """The recommendation as a backend-neutral ``CameraSpec``."""
        from ..render.contracts import CameraSpec

        return CameraSpec.looking_along(
            self.direction,
            target=target,
            up=self.up,
            distance=distance,
            projection=projection,
            ortho_scale=ortho_scale,
            fov_y_deg=fov_y_deg,
            near=near,
            far=far,
        )


def reference_canvas_dict() -> dict[str, Any]:
    return {
        "width": raster.REFERENCE_CANVAS_WIDTH,
        "height": raster.REFERENCE_CANVAS_HEIGHT,
        "scale": raster.REFERENCE_SCALE,
    }


def explicit_view(direction, up, *, entry: str | None = None, origin: str = "explicit"):
    """Wrap a caller or preset direction. It is reported, never replaced."""
    vector = np.asarray(direction, dtype=float)
    return ViewRecommendation(
        direction=tuple(float(v) for v in vector),
        up=tuple(float(v) for v in np.asarray(up, dtype=float)),
        strategy=origin,
        requested_strategy=origin,
        entry=entry,
    )


def view_from_parameters(
    matrix,
    parameters: axis_tilt.ViewParameters,
    *,
    strategy: str = "explicit_axis",
    entry: str | None = None,
    score: raster.ViewScore | None = None,
) -> ViewRecommendation:
    """A recommendation for explicit ``(axis, sense, vertical, yaw, pitch)``."""
    direction, up = parameters.camera(matrix)
    return ViewRecommendation(
        direction=tuple(float(v) for v in direction),
        up=tuple(float(v) for v in up),
        strategy=strategy,
        requested_strategy=strategy,
        entry=entry,
        axis=parameters.axis,
        sense=parameters.sense_symbol,
        vertical=parameters.vertical,
        yaw=parameters.yaw,
        pitch=parameters.pitch,
        score=None if score is None else score.base,
        terms={} if score is None else score.terms(),
        reference_canvas=None if score is None else reference_canvas_dict(),
    )


def lattice_camera(
    matrix,
    axis: str | None = None,
    *,
    sense: int = 1,
    vertical: str | None = None,
    yaw: float | None = None,
    pitch: float | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """``(direction, up)`` from the lattice alone, for renderers with no plan.

    Without ``axis`` this is the unscored default: the largest-face axis, the
    fixed vertical convention and the constant default tilt (``yaw`` and
    ``pitch`` override it). With ``axis`` it is the exact axis view; ``yaw``
    and ``pitch`` default to zero.
    """
    matrix = np.asarray(matrix, dtype=float)
    if axis is None:
        selection = axis_tilt.select_default(
            None,
            matrix,
            yaw=axis_tilt.DEFAULT_YAW_DEG if yaw is None else float(yaw),
            pitch=axis_tilt.DEFAULT_PITCH_DEG if pitch is None else float(pitch),
        )
        return selection.direction, selection.up
    parameters = axis_tilt.explicit_parameters(
        matrix,
        axis,
        sense=sense,
        vertical=vertical,
        yaw=0.0 if yaw is None else float(yaw),
        pitch=0.0 if pitch is None else float(pitch),
    )
    return parameters.camera(matrix)


def _has_points(points) -> bool:
    return points is not None and len(points) > 0


def _from_selection(
    chosen: axis_tilt.Selection, *, strategy: str, requested: str, entry, reason=None
) -> ViewRecommendation:
    parameters = chosen.parameters
    score = chosen.score
    return ViewRecommendation(
        direction=tuple(float(v) for v in chosen.direction),
        up=tuple(float(v) for v in chosen.up),
        strategy=strategy,
        requested_strategy=requested,
        entry=entry,
        reason=reason or chosen.reason,
        axis=None if parameters is None else parameters.axis,
        sense=None if parameters is None else parameters.sense_symbol,
        vertical=None if parameters is None else parameters.vertical,
        yaw=None if parameters is None else parameters.yaw,
        pitch=None if parameters is None else parameters.pitch,
        score=None if chosen.objective is None else float(chosen.objective),
        terms={} if score is None else score.terms(),
        selection=chosen.selection,
        reference_canvas=None if score is None else reference_canvas_dict(),
        tilt_weight=chosen.tilt_weight,
        candidates_scored=chosen.candidates_scored,
        best_score=None if chosen.best_objective is None else float(chosen.best_objective),
        preference_margin=chosen.margin,
    )


def recommend_view(
    drawn: DrawnScene | None = None,
    M=None,
    *,
    strategy: str | None = None,
    entry: str | None = None,
    has_cell: bool | None = None,
    tilt_weight: float | None = None,
    content_points=None,
    aspect: float = 1.0,
) -> ViewRecommendation:
    """Return the view for ``strategy`` (or the default for the scene).

    ``drawn`` is the :class:`~mat_viewer.viewpoint.drawn.DrawnScene` of the
    scene as it will be drawn; ``M`` is the lattice (rows are cell vectors).
    ``has_cell`` says whether the scene has a cell at all (default: ``M`` is
    given). Equal inputs give equal views. Without a drawn set ``axis_tilt``
    cannot score the candidates: it returns the unscored lattice default and
    says so in ``selection``.
    """
    if has_cell is None:
        has_cell = M is not None
    requested = str(
        strategy
        or default_view_strategy(has_cell=has_cell, has_content=_has_points(content_points))
    )
    if requested not in VIEW_STRATEGIES:
        raise ValueError(
            f"unknown view strategy {requested!r}; pick one of {VIEW_STRATEGIES}"
        )
    if tilt_weight is not None and requested != "axis_search":
        raise ValueError("tilt_weight applies only to the axis_search strategy")
    matrix = None if M is None else np.asarray(M, dtype=float)

    if requested == "content_pca":
        if not _has_points(content_points):
            raise ValueError("the content_pca strategy needs content points")
        from ..render.isosurface_framing import resolve_content_view

        resolved = resolve_content_view(content_points, width=1, height=1)
        return ViewRecommendation(
            direction=tuple(float(v) for v in np.asarray(resolved["direction"], dtype=float)),
            up=tuple(float(v) for v in np.asarray(resolved["up"], dtype=float)),
            strategy="content_pca",
            requested_strategy=requested,
            entry=entry,
        )
    if requested == "molecule":
        if drawn is None:
            raise ValueError("the molecule strategy needs the drawn set")
        chosen = axis_tilt.select_molecule(drawn, aspect=aspect)
        return _from_selection(chosen, strategy="molecule", requested=requested, entry=entry)
    if matrix is None:
        raise ValueError(f"the {requested} strategy needs a lattice matrix")
    if requested == "largest_face":
        axis = largest_face_camera_axis(matrix)
        parameters = axis_tilt.ViewParameters(axis, 1, default_vertical(matrix, axis))
        return view_from_parameters(matrix, parameters, strategy="largest_face", entry=entry)
    if requested == "axis_search":
        if drawn is None:
            raise ValueError("the axis_search strategy needs the drawn set")
        chosen = axis_tilt.select_search(
            drawn,
            matrix,
            tilt_weight=axis_tilt.DEFAULT_TILT_WEIGHT if tilt_weight is None else float(tilt_weight),
        )
        return _from_selection(chosen, strategy="axis_search", requested=requested, entry=entry)
    chosen = axis_tilt.select_default(drawn, matrix)
    return _from_selection(chosen, strategy="axis_tilt", requested=requested, entry=entry)


__all__ = [
    "DEFAULT_VIEW_STRATEGY",
    "VIEWPOINT_DEFAULTS_VERSION",
    "VIEW_STRATEGIES",
    "ViewRecommendation",
    "default_view_strategy",
    "explicit_view",
    "lattice_camera",
    "recommend_view",
    "reference_canvas_dict",
    "view_from_parameters",
]
