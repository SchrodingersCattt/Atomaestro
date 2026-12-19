"""Default and searched views, named as ``(axis, sense, vertical, yaw, pitch)``.

A view looks along a lattice axis (``a``, ``b``, ``c``, ``a*``, ``b*``,
``c*``, either sense) with a real lattice vector ``u`` standing vertical on
screen, then yaws about ``u`` and pitches about the screen-right. The cell
edges parallel to ``u`` stay exactly vertical for every yaw and pitch (no
roll). See :func:`mat_viewer.math.rotation.axis_tilt_camera`.

``select_default``
    The default for every scene that has a cell. The vertical follows a fixed
    convention (a, b -> c; c -> b), the tilt is a constant, and the 12
    axis/sense candidates are scored as they will be drawn. Lowest score
    wins; ties go to the fixed candidate order. A scene with more drawn atoms
    than :data:`LARGE_SCENE_ATOMS` skips scoring and uses the largest-face axis
    with the same vertical and tilt.
``select_search``
    Opt-in. Every axis, sense and admissible real vertical on a small grid of
    yaw and pitch angles, scored with a tilt penalty, in two stages.

Both are deterministic: no randomness, a fixed candidate order, fixed ties.
The score is evaluated on the reference canvas of
:mod:`mat_viewer.viewpoint.raster`, so the choice never depends on the
export size.
"""

from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass

import numpy as np

from ..math.rotation import (
    admissible_verticals,
    axis_tilt_camera,
    default_vertical,
    largest_face_camera_axis,
    lattice_axes,
)
from . import raster
from .drawn import DrawnScene

# Constant default tilt in degrees; independent of the output size.
DEFAULT_YAW_DEG = 2.0
DEFAULT_PITCH_DEG = 2.0

# Candidate order, used for deterministic ties: c*, a*, b*, c, a, b with + first.
AXIS_ORDER = ("c*", "a*", "b*", "c", "a", "b")
SENSES = (1, -1)
# Scores closer than this are a tie (search and the molecule sweep).
TIE_TOLERANCE = 1.0e-3
# The default view prefers the fixed candidate order within this absolute
# score margin of the lowest score, so a noise-level gap between two axes
# (or the two senses of one axis) does not decide the view.
PREFERENCE_MARGIN = 0.05
# Two base directions closer than this are the same view (a == a* in an
# orthogonal cell); the first in candidate order is kept.
SAME_DIRECTION_DEG = 0.5

# More drawn atoms than this: the default skips scoring (see select_default).
LARGE_SCENE_ATOMS = 2000
# Estimated raster work above this also skips scoring (degenerate geometry:
# long primitives next to tiny features). Ordinary scenes stay below 4e6.
LARGE_SCENE_RASTER_WORK = 8.0e6

# Search grid. ``COARSE`` is stage 1, ``FINE`` is stage 2 on the best combinations.
SEARCH_ANGLES_COARSE = (0.0, 2.0, -2.0, 5.0, -5.0)
SEARCH_ANGLES_FINE = (0.0, 2.0, -2.0, 3.0, -3.0, 5.0, -5.0)
SEARCH_REFINED_COMBINATIONS = 3
# Search objective: base score + tilt weight * tilt / TILT_REFERENCE_DEG.
DEFAULT_TILT_WEIGHT = 0.1
TILT_REFERENCE_DEG = 5.0


@dataclass(frozen=True)
class ViewParameters:
    """The five numbers that name a view."""

    axis: str
    sense: int
    vertical: str
    yaw: float = 0.0
    pitch: float = 0.0

    @property
    def sense_symbol(self) -> str:
        return "+" if self.sense > 0 else "-"

    @property
    def tilt(self) -> float:
        """Total tilt in units of :data:`TILT_REFERENCE_DEG`."""
        return math.hypot(self.yaw, self.pitch) / TILT_REFERENCE_DEG

    def label(self) -> str:
        return (
            f"{self.sense_symbol}{self.axis}, {self.vertical} vertical, "
            f"yaw {self.yaw:g}, pitch {self.pitch:g}"
        )

    def camera(self, matrix) -> tuple[np.ndarray, np.ndarray]:
        return axis_tilt_camera(
            matrix, self.axis, self.sense, self.vertical, self.yaw, self.pitch
        )


@dataclass(frozen=True)
class Selection:
    """A chosen view with its score terms and how it was chosen."""

    parameters: ViewParameters | None  # None for a molecule (no lattice axis)
    direction: np.ndarray
    up: np.ndarray
    score: raster.ViewScore | None
    objective: float | None
    candidates_scored: int
    selection: str  # "scored", "search" or "large_scene"
    tilt_weight: float | None = None
    reason: str | None = None
    best_objective: float | None = None  # lowest score among the candidates
    margin: float | None = None  # preference margin used (default view only)


def prefer_in_order(values, margin: float = PREFERENCE_MARGIN) -> int:
    """Index of the first value within ``margin`` of the lowest, in order."""
    values = [float(value) for value in values]
    lowest = min(values)
    for index, value in enumerate(values):
        if value <= lowest + margin:
            return index
    raise ValueError("no values")  # pragma: no cover


def axis_candidates(matrix) -> list[tuple[str, int, str]]:
    """Axis/sense candidates in tie-break order with their default vertical.

    Directions closer than :data:`SAME_DIRECTION_DEG` to an earlier candidate
    are dropped (``c`` after ``c*`` in an orthogonal cell).
    """
    axes = lattice_axes(matrix)
    cos_same = math.cos(math.radians(SAME_DIRECTION_DEG))
    kept: list[tuple[str, int, str]] = []
    directions: list[np.ndarray] = []
    for axis in AXIS_ORDER:
        for sense in SENSES:
            base = sense * axes[axis]
            if any(float(np.dot(base, other)) > cos_same for other in directions):
                continue
            directions.append(base)
            kept.append((axis, sense, default_vertical(matrix, axis)))
    return kept


def _score(drawn: DrawnScene, matrix, parameters: ViewParameters):
    direction, up = parameters.camera(matrix)
    return direction, up, raster.score_view(drawn, direction, up)


def _selection(drawn, matrix, parameters, score, objective, count, kind, weight=None, reason=None):
    direction, up = parameters.camera(matrix)
    return Selection(
        parameters=parameters,
        direction=direction,
        up=up,
        score=score,
        objective=objective,
        candidates_scored=count,
        selection=kind,
        tilt_weight=weight,
        reason=reason,
    )


def select_default(
    drawn: DrawnScene | None,
    matrix,
    *,
    yaw: float = DEFAULT_YAW_DEG,
    pitch: float = DEFAULT_PITCH_DEG,
    large_scene_atoms: int | None = None,
) -> Selection:
    """The default view of a scene with a cell (strategy ``axis_tilt``).

    Without a drawn set (``drawn is None``) or above ``large_scene_atoms``
    drawn atoms, nothing is scored: the axis is the normal of the largest
    lattice face (``c*`` on ties), sense ``+``, with the same vertical
    convention and tilt. The result says so in ``selection``.
    """
    matrix = np.asarray(matrix, dtype=float)
    if large_scene_atoms is None:
        large_scene_atoms = LARGE_SCENE_ATOMS
    too_costly = drawn is not None and drawn.n_atoms <= large_scene_atoms and (
        raster.estimated_raster_work(drawn) > LARGE_SCENE_RASTER_WORK
    )
    unscored = drawn is None or drawn.n_atoms > large_scene_atoms or too_costly
    if unscored:
        axis = largest_face_camera_axis(matrix)
        parameters = ViewParameters(axis, 1, default_vertical(matrix, axis), yaw, pitch)
        reason = (
            "no drawn set was supplied"
            if drawn is None
            else (
                "drawn primitives too long for the scoring raster; used the largest-face axis"
                if too_costly
                else f"more than {large_scene_atoms} drawn atoms; used the largest-face axis"
            )
        )
        return _selection(drawn, matrix, parameters, None, None, 0, "lattice_only" if drawn is None else "large_scene", reason=reason)
    scored: list[tuple[float, ViewParameters, object]] = []
    for axis, sense, vertical in axis_candidates(matrix):
        parameters = ViewParameters(axis, sense, vertical, yaw, pitch)
        _direction, _up, score = _score(drawn, matrix, parameters)
        scored.append((score.base, parameters, score))
    index = prefer_in_order([item[0] for item in scored], PREFERENCE_MARGIN)
    value, parameters, score = scored[index]
    selection = _selection(drawn, matrix, parameters, score, value, len(scored), "scored")
    return dataclasses.replace(
        selection,
        best_objective=min(item[0] for item in scored),
        margin=PREFERENCE_MARGIN,
    )


def _combinations(matrix) -> list[tuple[str, int, str]]:
    combos: list[tuple[str, int, str]] = []
    for axis, sense, _default in axis_candidates(matrix):
        for vertical in admissible_verticals(matrix, axis):
            combos.append((axis, sense, vertical))
    return combos


def select_search(
    drawn: DrawnScene,
    matrix,
    *,
    tilt_weight: float = DEFAULT_TILT_WEIGHT,
) -> Selection:
    """Opt-in free search (strategy ``axis_search``).

    Stage 1 scores every axis x sense x admissible vertical on the
    ``SEARCH_ANGLES_COARSE`` grid of (yaw, pitch). Stage 2 scores the full
    ``SEARCH_ANGLES_FINE`` grid for the ``SEARCH_REFINED_COMBINATIONS`` best
    combinations. The objective is ``base + tilt_weight * tilt / 5 deg``;
    scores within :data:`TIE_TOLERANCE` go to the smaller tilt, then the
    candidate order. The result is always nameable as
    ``(axis, sense, vertical, yaw, pitch)``.
    """
    if not (math.isfinite(tilt_weight) and tilt_weight >= 0.0):
        raise ValueError("tilt_weight must be finite and non-negative")
    matrix = np.asarray(matrix, dtype=float)
    combos = _combinations(matrix)
    rows: list[tuple[int, float, float, float, float, raster.ViewScore]] = []
    seen: set[tuple[int, float, float]] = set()

    def evaluate(index: int, yaw: float, pitch: float) -> None:
        key = (index, yaw, pitch)
        if key in seen:
            return
        seen.add(key)
        axis, sense, vertical = combos[index]
        parameters = ViewParameters(axis, sense, vertical, yaw, pitch)
        _direction, _up, score = _score(drawn, matrix, parameters)
        objective = score.base + tilt_weight * parameters.tilt
        rows.append((index, yaw, pitch, parameters.tilt, objective, score))

    for index in range(len(combos)):
        for yaw in SEARCH_ANGLES_COARSE:
            for pitch in SEARCH_ANGLES_COARSE:
                evaluate(index, yaw, pitch)
    stage_one = {}
    for index, _yaw, _pitch, _tilt, objective, _score_ in rows:
        stage_one[index] = min(stage_one.get(index, math.inf), objective)
    refined = sorted(stage_one, key=lambda index: (stage_one[index], index))
    for index in refined[:SEARCH_REFINED_COMBINATIONS]:
        for yaw in SEARCH_ANGLES_FINE:
            for pitch in SEARCH_ANGLES_FINE:
                evaluate(index, yaw, pitch)
    lowest = min(row[4] for row in rows)
    tied = [row for row in rows if row[4] <= lowest + TIE_TOLERANCE]
    index, yaw, pitch, _tilt, objective, score = min(
        tied, key=lambda row: (row[3], row[0], row[1], row[2])
    )
    axis, sense, vertical = combos[index]
    parameters = ViewParameters(axis, sense, vertical, yaw, pitch)
    return _selection(
        drawn, matrix, parameters, score, objective, len(rows), "search", weight=tilt_weight
    )


def explicit_parameters(
    matrix,
    axis: str,
    *,
    sense: int = 1,
    vertical: str | None = None,
    yaw: float = 0.0,
    pitch: float = 0.0,
) -> ViewParameters:
    """Validate explicit flags; an inadmissible vertical raises ``ValueError``."""
    from ..math.rotation import canonical_axis

    key = canonical_axis(axis)
    chosen = vertical if vertical is not None else default_vertical(matrix, key)
    # axis_tilt_camera validates admissibility and the vertical's name.
    axis_tilt_camera(matrix, key, sense, chosen, yaw, pitch)
    return ViewParameters(key, int(sense), chosen, float(yaw), float(pitch))


# --- molecule without a cell ------------------------------------------------

# Two principal variances closer than this ratio make the face-on axis undefined.
DEGENERATE_VARIANCE_RATIO = 1.05
DEGENERATE_SWEEP_STEP_DEG = 15


def _signed(axis: np.ndarray, centred: np.ndarray) -> np.ndarray:
    projected = centred @ axis
    skew = float((projected**3).sum())
    if abs(skew) < 1e-6:
        nonzero = projected[np.abs(projected) > 1e-6]
        skew = float(nonzero[0]) if len(nonzero) else 1.0
    return axis if skew > 0 else -axis


def select_molecule(drawn: DrawnScene, *, aspect: float = 1.0) -> Selection:
    """View of a finite molecule: look along its smallest-variance axis.

    Principal axes of the drawn atom centres (unweighted); signs follow the
    positive third moment. Up is the middle axis, so the longest extent runs
    along the frame's long side (swapped for a portrait ``aspect`` < 1). When
    the two smallest variances are within
    :data:`DEGENERATE_VARIANCE_RATIO` (and not both zero, a collinear
    molecule, which looks across its line) the face-on axis is undefined (an S4
    molecule): that plane is swept in :data:`DEGENERATE_SWEEP_STEP_DEG`
    steps, anchored on the atom farthest from the unique axis, and the
    lowest score wins.
    """
    if drawn.n_atoms == 0:
        raise ValueError("a molecule view needs at least one drawn atom")
    centred = drawn.centers - drawn.centers.mean(axis=0)
    if drawn.n_atoms < 2:
        direction = np.array([0.0, 0.0, 1.0])
        up = np.array([0.0, 1.0, 0.0])
        return Selection(None, direction, up, None, None, 0, "molecule")
    values, vectors = np.linalg.eigh(centred.T @ centred / len(centred))
    axes = [_signed(vectors[:, k], centred) for k in range(3)]
    candidates: list[tuple[np.ndarray, np.ndarray | None]] = []
    # A collinear molecule has two zero variances: every direction across the
    # line is equivalent, so the principal axes are already a valid view.
    collinear = values[1] <= 1.0e-12 * max(float(values[2]), 1.0e-12)
    if not collinear and values[1] <= DEGENERATE_VARIANCE_RATIO * values[0]:
        unique = axes[2]
        perpendicular = centred - np.outer(centred @ unique, unique)
        far = int(np.argmax(np.round(np.linalg.norm(perpendicular, axis=1), 6)))
        first = perpendicular[far] / np.linalg.norm(perpendicular[far])
        axes = [first, np.cross(unique, first), unique]
        for degrees in range(0, 180, DEGENERATE_SWEEP_STEP_DEG):
            theta = math.radians(degrees)
            direction = math.cos(theta) * axes[0] + math.sin(theta) * axes[1]
            inplane = -math.sin(theta) * axes[0] + math.cos(theta) * axes[1]
            candidates.append(
                (direction, inplane if values[2] > values[1] * DEGENERATE_VARIANCE_RATIO else None)
            )
    else:
        candidates.append((axes[0], axes[1]))
    best = None
    for direction, up in candidates:
        if up is None:
            options = [axes[1] - (axes[1] @ direction) * direction, axes[2] - (axes[2] @ direction) * direction]
            options = [o / np.linalg.norm(o) for o in options if np.linalg.norm(o) > 0.3]
            up = max(options, key=lambda o: _fill(drawn, direction, o))
        if aspect < 1.0:
            up = np.cross(direction, up)
        score = raster.score_view(drawn, direction, up)
        if best is None or score.base < best[2].base - TIE_TOLERANCE:
            best = (direction, up, score)
    direction, up, score = best
    return Selection(None, direction, up, score, score.base, len(candidates), "molecule")


def _fill(drawn: DrawnScene, direction, up) -> float:
    from .drawn import screen_basis

    right, screen_up, _ = screen_basis(direction, up)
    x0, x1, y0, y1 = drawn.support(right, screen_up)
    return raster.content_fill(
        x1 - x0, y1 - y0, raster.REFERENCE_CANVAS_WIDTH / raster.REFERENCE_CANVAS_HEIGHT
    )


__all__ = [
    "AXIS_ORDER",
    "DEFAULT_PITCH_DEG",
    "DEFAULT_TILT_WEIGHT",
    "DEFAULT_YAW_DEG",
    "LARGE_SCENE_ATOMS",
    "LARGE_SCENE_RASTER_WORK",
    "Selection",
    "ViewParameters",
    "axis_candidates",
    "explicit_parameters",
    "select_default",
    "select_molecule",
    "select_search",
]
