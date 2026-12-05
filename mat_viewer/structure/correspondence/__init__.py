"""Shared site correspondence for comparison and path generation.

Callers pass an object with ``snapshot``, ``target_snapshot``, ``crystal``,
and ``target``. The request is a ``CorrespondenceRequest``, not a comparison
option object.
"""

from __future__ import annotations

from .contracts import CorrespondenceRequest
from .resolver import resolve_correspondence

__all__ = ["CorrespondenceRequest", "resolve_correspondence"]
