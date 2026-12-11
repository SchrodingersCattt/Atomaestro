"""Explicit disorder-resolution states shared by the loader and analysis.

Four states are visible at the load and resolve entries. The decision table
that both entries follow is in ``docs/agents/effects_api.md``:

* ``no_disorder`` — the source was inspected and has no competing disorder.
* ``candidates`` — the solver, or the occupancy rule for explicit assemblies,
  selected ordered alternatives from the canonical input.
* ``degraded`` — the solver produced a selection that could not be applied in
  full; the structure is still known to be disordered.
* ``failure`` — inspection or the solver failed, the solver returned no usable
  candidate, or MolCrysKit was refused. This state is never reported as an
  ordered structure.

A bundle keeps the load-time record and the latest Resolve record under
separate keys, so a Resolve run never replaces what the loader found.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

NO_DISORDER = "no_disorder"
CANDIDATES = "candidates"
DEGRADED = "degraded"
FAILURE = "failure"

DISORDER_STATUSES = frozenset({NO_DISORDER, CANDIDATES, DEGRADED, FAILURE})

# Bundle attribute and scene key for each record.
LOAD_RESOLUTION_KEY = "disorder_resolution"
ANALYSIS_RESOLUTION_KEY = "analysis_disorder_resolution"
RESOLUTION_KEYS = (LOAD_RESOLUTION_KEY, ANALYSIS_RESOLUTION_KEY)

# A missing file has no bytes to hash. Callers must not treat that token as a
# content hit across different paths.
_UNAVAILABLE_PREFIX = "unavailable:"


class DisorderSolverError(RuntimeError):
    """The disorder solver failed and did not produce a selection."""


def require_disorder_status(status: str) -> str:
    """Reject an unknown status, including when Python assertions are stripped."""

    if status not in DISORDER_STATUSES:
        raise ValueError(f"unknown disorder resolution status {status!r}")
    return status


@dataclass(frozen=True)
class DisorderResolution:
    """One load or analysis outcome. ``status`` is the caller-visible state."""

    status: str
    detail: str
    path: str = "none"
    error_type: str | None = None
    error_message: str | None = None
    warnings: tuple[dict[str, str], ...] = ()

    def __post_init__(self) -> None:
        require_disorder_status(self.status)

    @classmethod
    def from_error(cls, status: str, detail: str, exc: BaseException, *, path: str) -> DisorderResolution:
        return cls(
            status=status,
            detail=detail,
            path=path,
            error_type=type(exc).__name__,
            error_message=str(exc),
        )

    def with_warnings(self, extra: Any) -> DisorderResolution:
        """Return this resolution with ``extra`` diagnostics appended."""

        added = tuple(dict(item) for item in extra or () if item)
        if not added:
            return self
        return replace(self, warnings=self.warnings + added)

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "detail": self.detail,
            "path": self.path,
            "error_type": self.error_type,
            "error_message": self.error_message,
            "warnings": [dict(item) for item in self.warnings],
        }


class DisorderSummaries(list):
    """Replica rows plus the resolution that produced them.

    Equality with a plain list stays true so existing callers that only
    inspect the rows keep working. The status lives on the list because an
    empty row set is both the ordered case and a failed solve.
    """

    def __init__(self, rows: Any = (), *, resolution: DisorderResolution) -> None:
        super().__init__(rows)
        self.resolution = resolution

    @property
    def status(self) -> str:
        return self.resolution.status

    @property
    def detail(self) -> str:
        return self.resolution.detail


def copy_resolutions(scene: dict[str, Any], owner: Any) -> dict[str, Any]:
    """Copy the owner's load and Resolve records onto ``scene``.

    The bundle owns both records. Cached, rebuilt, and transformed scenes read
    them here, so a display change does not drop them and a later Resolve is
    not frozen out of a cached scene.
    """

    for key in RESOLUTION_KEYS:
        payload = getattr(owner, key, None)
        if payload:
            scene[key] = dict(payload)
    return scene


def disorder_content_token(cif_path: str) -> str:
    """Return a content hash, or an unavailable token when the path cannot be read."""

    path = Path(cif_path)
    try:
        payload = path.read_bytes()
    except OSError:
        return _UNAVAILABLE_PREFIX + str(path)
    return hashlib.sha256(payload).hexdigest()


def content_token_is_hash(token: str) -> bool:
    return not token.startswith(_UNAVAILABLE_PREFIX)


def candidate_resolution(result: dict[str, Any]) -> str:
    """Classify a disorder-set payload without treating every empty set as ordered.

    An explicit ``resolution`` value wins. Rows are ``candidates``; a
    ``ResolverFallback`` notice does not change that, because the fallback
    reads the same canonical crystal. With no rows a ``NoExclusiveSites``
    warning is the ordered signal. Any other empty set is a failure.
    """

    recorded = result.get("resolution")
    if recorded in DISORDER_STATUSES:
        return str(recorded)
    if result.get("candidates"):
        return CANDIDATES
    warnings = result.get("warnings") or []
    categories = {
        item.get("category")
        for item in warnings
        if isinstance(item, dict)
    }
    if "NoExclusiveSites" in categories:
        return NO_DISORDER
    return FAILURE
