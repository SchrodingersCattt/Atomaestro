"""Choose one correspondence method and check the resulting map."""

from __future__ import annotations

from .contracts import CorrespondenceRequest
from .explicit import explicit_mapping
from .graph import unique_graph_mapping
from .lineage import lineage_mapping


def resolve_correspondence(inputs, request: CorrespondenceRequest, *, same_cell: bool):
    """Return ``(source_site_id -> target_site_id, method)``."""

    if request.site_map is not None:
        mapping, method = explicit_mapping(request.site_map)
    else:
        lineage = lineage_mapping(inputs.snapshot, inputs.target_snapshot)
        if lineage is not None:
            mapping, method = lineage
        elif request.match == "unique_graph":
            mapping, method = unique_graph_mapping(inputs, same_cell), "molcryskit_unique_graph"
        else:
            raise ValueError("independent structures need site_map or match='unique_graph'")
    source_ids = {site.site_id for site in inputs.snapshot.sites}
    target_ids = {site.site_id for site in inputs.target_snapshot.sites}
    if (
        len(set(mapping.values())) != len(mapping)
        or not set(mapping) <= source_ids
        or not set(mapping.values()) <= target_ids
    ):
        raise ValueError("correspondence must be injective and name sites on the declared sides")
    return mapping, method
