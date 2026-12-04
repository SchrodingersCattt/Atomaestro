"""Shared numeric tolerances and interpolation bounds for path export."""

from __future__ import annotations

from ..operations.budgets import MAX_FRAMES, MAX_SITE_FRAMES

CELL_TOLERANCE_A = 1.0e-7
DEFAULT_ENDPOINT_TOLERANCE_A = 1.0e-5

__all__ = [
    "CELL_TOLERANCE_A",
    "DEFAULT_ENDPOINT_TOLERANCE_A",
    "MAX_FRAMES",
    "MAX_SITE_FRAMES",
]
