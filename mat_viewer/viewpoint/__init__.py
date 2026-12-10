"""Automatic viewpoint selection for crystal structure visualization.

This module scores candidate camera directions by projecting atoms onto
the screen plane and evaluating occlusion, organic-plane coverage, depth
spread, cluster separation, and other heuristics.

Public API
----------
recommend_view
    The single entry point used by catalog loads, uploads, ``mat-vis serve
    --cif``, the ``mat-vis render`` default camera and the ``recommend``
    camera action. Returns a :class:`ViewRecommendation` with diagnostics.
ViewRecommendation
    Direction, up vector, strategy and diagnostics; ``camera_spec()``
    builds a ``CameraSpec``.
VIEW_STRATEGIES, ENTRY_DEFAULT_STRATEGIES, VIEWPOINT_DEFAULTS_VERSION
    Strategy names and the versioned per-entry defaults.
auto_view_dir
    Pick the best viewing direction for a crystal. Supports custom scoring
    weights via the *weights* kwarg or through pre-registered profiles.
search_view_direction
    The occlusion search behind ``auto_view_dir``, with diagnostics.
register_view_score_weights
    Register a new named weight profile (or override an existing one).
list_view_score_weights
    List all available weight profile names.
VIEW_SCORE_WEIGHTS
    Built-in weight profiles (default, MPEP, HPEP).
VIEW_GROUP_SELECTORS
    Named group selectors for the occlusion scorer.
"""
from __future__ import annotations

from .core import (
    VIEW_GROUP_SELECTORS,
    VIEW_SCORE_WEIGHTS,
    auto_view_dir,
    clear_view_cache,
    list_view_score_weights,
    register_view_score_weights,
    search_view_direction,
)
from .recommend import (
    ENTRY_DEFAULT_STRATEGIES,
    VIEW_STRATEGIES,
    VIEWPOINT_DEFAULTS_VERSION,
    ViewRecommendation,
    default_view_strategy,
    recommend_view,
)

__all__ = [
    "ENTRY_DEFAULT_STRATEGIES",
    "VIEW_GROUP_SELECTORS",
    "VIEW_SCORE_WEIGHTS",
    "VIEW_STRATEGIES",
    "VIEWPOINT_DEFAULTS_VERSION",
    "ViewRecommendation",
    "auto_view_dir",
    "clear_view_cache",
    "default_view_strategy",
    "list_view_score_weights",
    "recommend_view",
    "register_view_score_weights",
    "search_view_direction",
]
