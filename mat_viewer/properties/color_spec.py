"""Colour-spec checks that stay active under ``python -O``."""

from __future__ import annotations

from typing import TypeVar

_Spec = TypeVar("_Spec")


def require_color_spec(resolved: _Spec | None) -> _Spec:
    """Reject a missing colour spec without using ``assert``."""

    if resolved is None:
        raise ValueError("atom property color spec is required")
    return resolved
