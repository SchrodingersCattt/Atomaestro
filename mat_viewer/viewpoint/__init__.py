"""Automatic viewpoint selection for crystal structure visualization.

A view is named by five numbers: a lattice axis and sense, the real lattice
vector that stands vertical on screen, a yaw and a pitch in degrees. The cell
edges parallel to the vertical stay exactly vertical for every yaw and
pitch. The view depends on geometry only: the lattice, the drawn primitives
and the cell edges.

Public API
----------
recommend_view
    The single entry point used by ``mat-vis render``, HTML export,
    ``mat-vis serve``, the WebGL viewer, the TUI and the ``recommend``
    camera action. Returns a :class:`ViewRecommendation`.
DrawnScene, drawn_from_plan
    The drawn set (atom spheres, bond cylinders, cell edges) a view is
    scored on, read from a prepared render plan.
select_default, select_search, select_molecule
    The default for a cell (``axis_tilt``), the opt-in search
    (``axis_search``) and the rule for a finite molecule.
VIEW_STRATEGIES, VIEWPOINT_DEFAULTS_VERSION
    Strategy names and the version of the defaults.
"""
from __future__ import annotations

from .axis_tilt import (
    DEFAULT_PITCH_DEG,
    DEFAULT_TILT_WEIGHT,
    DEFAULT_YAW_DEG,
    Selection,
    ViewParameters,
    select_default,
    select_molecule,
    select_search,
)
from .drawn import DrawnScene, drawn_from_plan, drawn_from_primitives
from .recommend import (
    DEFAULT_VIEW_STRATEGY,
    VIEW_STRATEGIES,
    VIEWPOINT_DEFAULTS_VERSION,
    ViewRecommendation,
    default_view_strategy,
    explicit_view,
    lattice_camera,
    recommend_view,
    view_from_parameters,
)

__all__ = [
    "DEFAULT_PITCH_DEG",
    "DEFAULT_TILT_WEIGHT",
    "DEFAULT_VIEW_STRATEGY",
    "DEFAULT_YAW_DEG",
    "DrawnScene",
    "Selection",
    "VIEW_STRATEGIES",
    "VIEWPOINT_DEFAULTS_VERSION",
    "ViewParameters",
    "ViewRecommendation",
    "default_view_strategy",
    "drawn_from_plan",
    "drawn_from_primitives",
    "explicit_view",
    "lattice_camera",
    "recommend_view",
    "select_default",
    "select_molecule",
    "select_search",
    "view_from_parameters",
]
