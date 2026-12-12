"""One entry point for the initial camera direction.

Catalog loads, browser uploads, ``mat-vis serve --cif``, the ``mat-vis
render`` / HTML-export default camera, and the ``recommend`` camera action
all call :func:`recommend_view`. A named strategy picks the direction:

``occlusion``
    The projected-overlap scorer in :mod:`mat_viewer.viewpoint.core`.
``largest_face``
    The reciprocal normal of the largest lattice face.
``content_pca``
    The content-cloud direction used to frame isosurfaces.
``fixed``
    A caller-supplied fixed direction (the diagonal by default).
``auto``
    Opt-in. Uses ``content_pca`` when content points are given, otherwise
    ``occlusion`` when atoms are given, otherwise ``largest_face``. The
    chosen strategy and the reason are recorded.

Each entry has a default strategy in :data:`ENTRY_DEFAULT_STRATEGIES`. The
table is versioned by :data:`VIEWPOINT_DEFAULTS_VERSION`; a change to a
default is a new version, not a silent edit. An explicit direction or
camera from a caller or preset is never replaced by a recommendation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Mapping

import numpy as np

from ..math.rotation import axis_camera_basis, largest_face_camera_axis
from . import core as _core

VIEW_STRATEGIES = ("occlusion", "largest_face", "content_pca", "fixed", "auto")
VIEWPOINT_DEFAULTS_VERSION = 1

# Version 1. ``catalog`` and ``render`` keep the defaults they had before
# this table existed. ``upload`` (browser upload) and ``cli``
# (``mat-vis serve --cif``) switched from the fixed diagonal to the scorer
# used by the catalog, so the same file opens with the same direction from
# every viewer entry. Every source not listed here keeps ``fixed``.
ENTRY_DEFAULT_STRATEGIES: Mapping[str, str] = MappingProxyType(
    {
        "catalog": "occlusion",
        "upload": "occlusion",
        "cli": "occlusion",
        "recommend": "occlusion",
        "render": "largest_face",
    }
)

FIXED_VIEW_DIRECTION = tuple(float(v) for v in np.ones(3) / np.sqrt(3.0))
FIXED_VIEW_UP = (0.0, 0.0, 1.0)


def default_view_strategy(entry: str | None, *, has_content: bool = False) -> str:
    """Default strategy for an entry. A render with isosurface content
    keeps its content framing."""
    if entry == "render" and has_content:
        return "content_pca"
    return ENTRY_DEFAULT_STRATEGIES.get(str(entry or ""), "fixed")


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
    """A camera direction plus the diagnostics that explain it."""

    direction: tuple[float, float, float]
    up: tuple[float, float, float]
    strategy: str
    requested_strategy: str
    entry: str | None = None
    defaults_version: int = VIEWPOINT_DEFAULTS_VERSION
    reason: str | None = None
    axis: str | None = None
    score: float | None = None
    terms: Mapping[str, float] = field(default_factory=dict)
    weights: Mapping[str, float] = field(default_factory=dict)
    candidates: tuple[Mapping[str, Any], ...] = ()
    candidates_scored: int = 0
    scored_atom_count: int | None = None
    exclusions: Mapping[str, int] = field(default_factory=dict)
    scale_policy: str | None = None
    selector: str | None = None
    reference: Mapping[str, Any] | None = None
    warnings: tuple[str, ...] = ()
    cached: bool = False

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
            "score": None if self.score is None else float(self.score),
            "terms": _plain(self.terms),
            "weights": _plain(self.weights),
            "candidates": _plain(self.candidates),
            "candidates_scored": int(self.candidates_scored),
            "scored_atom_count": self.scored_atom_count,
            "exclusions": _plain(self.exclusions),
            "scale_policy": self.scale_policy,
            "selector": self.selector,
            "reference": _plain(self.reference),
            "warnings": list(self.warnings),
            "cached": bool(self.cached),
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


def _has_points(points) -> bool:
    return points is not None and len(points) > 0


def _choose_auto(atoms, M, content_points) -> tuple[str, str]:
    if _has_points(content_points):
        return "content_pca", "content points were supplied"
    if atoms:
        return "occlusion", "atoms were supplied"
    if M is not None:
        return "largest_face", "no atoms or content points; used the lattice"
    return "fixed", "no atoms, content points or lattice"


def recommend_view(
    atoms=None,
    M=None,
    cell=None,
    *,
    strategy: str | None = None,
    entry: str | None = None,
    compound_name: str | None = None,
    weights: Mapping[str, float] | None = None,
    molcrys_analysis=None,
    selector=None,
    content_points=None,
    fixed_direction=None,
    fixed_up=None,
) -> ViewRecommendation:
    """Return the direction for ``strategy`` (or the entry's default).

    ``atoms``, ``M``, ``cell``, ``compound_name``, ``weights``,
    ``molcrys_analysis`` and ``selector`` feed the ``occlusion`` scorer.
    ``content_points`` feeds ``content_pca``. Equal inputs give equal
    directions: the scorer is deterministic and its cache is keyed by
    content, including every atom field and the parts of a supplied
    ``molcrys_analysis`` the scorer reads.

    ``occlusion`` scores the source structure's MolCrysKit formula unit,
    selected from ``atoms`` and ``molcrys_analysis``. It does not see a
    displayed supercell, slab, crop or fragment selection, so the direction
    is the same whatever the scene currently displays.
    """
    requested = str(
        strategy
        or default_view_strategy(entry, has_content=_has_points(content_points))
    )
    if requested not in VIEW_STRATEGIES:
        raise ValueError(
            f"unknown view strategy {requested!r}; pick one of {VIEW_STRATEGIES}"
        )
    chosen, reason = requested, None
    if requested == "auto":
        chosen, reason = _choose_auto(atoms, M, content_points)
    warnings: tuple[str, ...] = ()
    if chosen == "occlusion" and (not atoms or M is None):
        if strategy is not None:
            raise ValueError("the occlusion strategy needs atoms and a lattice matrix")
        # An entry default must not fail a load that has nothing to score.
        chosen, reason = "fixed", "no atoms to score; used the fixed direction"
    if weights and chosen != "occlusion":
        warnings = (f"view weights apply only to the occlusion strategy; {chosen} ignored them",)
    base = {"requested_strategy": requested, "entry": entry, "reason": reason}

    if chosen == "occlusion":
        search = _core.search_view_direction(
            atoms,
            M,
            cell,
            compound_name=compound_name,
            weights=dict(weights) if weights else None,
            molcrys_analysis=molcrys_analysis,
            selector=selector,
        )
        return ViewRecommendation(
            direction=search.direction,
            up=search.up,
            strategy="occlusion",
            score=search.score,
            terms=search.terms,
            weights=search.weights,
            candidates=search.candidates,
            candidates_scored=search.candidates_scored,
            scored_atom_count=search.scored_atom_count,
            exclusions=search.exclusions,
            scale_policy=search.scale_policy,
            selector=search.selector,
            reference=search.reference,
            warnings=warnings + tuple(search.warnings),
            cached=search.cached,
            **base,
        )
    if chosen == "largest_face":
        if M is None:
            raise ValueError("the largest_face strategy needs a lattice matrix")
        axis = largest_face_camera_axis(np.asarray(M, dtype=float))
        basis = axis_camera_basis(np.asarray(M, dtype=float), axis)
        return ViewRecommendation(
            direction=tuple(float(v) for v in basis[2]),
            up=tuple(float(v) for v in basis[1]),
            strategy="largest_face",
            axis=axis,
            warnings=warnings,
            **base,
        )
    if chosen == "content_pca":
        if not _has_points(content_points):
            raise ValueError("the content_pca strategy needs content points")
        from ..render.isosurface_framing import resolve_content_view

        resolved = resolve_content_view(content_points, width=1, height=1)
        return ViewRecommendation(
            direction=tuple(float(v) for v in np.asarray(resolved["direction"], dtype=float)),
            up=tuple(float(v) for v in np.asarray(resolved["up"], dtype=float)),
            strategy="content_pca",
            warnings=warnings,
            **base,
        )
    direction = np.asarray(
        FIXED_VIEW_DIRECTION if fixed_direction is None else fixed_direction, dtype=float
    )
    if direction.shape != (3,) or not np.all(np.isfinite(direction)) or not np.any(direction):
        raise ValueError("the fixed strategy needs a finite non-zero direction")
    up = np.asarray(FIXED_VIEW_UP if fixed_up is None else fixed_up, dtype=float)
    return ViewRecommendation(
        direction=tuple(float(v) for v in direction),
        up=tuple(float(v) for v in up),
        strategy="fixed",
        warnings=warnings,
        **base,
    )


__all__ = [
    "ENTRY_DEFAULT_STRATEGIES",
    "FIXED_VIEW_DIRECTION",
    "FIXED_VIEW_UP",
    "VIEWPOINT_DEFAULTS_VERSION",
    "VIEW_STRATEGIES",
    "ViewRecommendation",
    "default_view_strategy",
    "explicit_view",
    "recommend_view",
]
