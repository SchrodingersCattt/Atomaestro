"""Request fields shared by comparison and path correspondence."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class CorrespondenceRequest:
    """How to name a source site on the target structure.

    ``site_map`` is an explicit source-id to target-id map. ``match`` selects
    lineage, including an identical fingerprint, or a unique graph isomorphism.
    """

    site_map: dict[str, str] | None = None
    match: Literal["lineage", "unique_graph"] = "lineage"
