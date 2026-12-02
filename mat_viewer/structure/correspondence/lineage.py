"""Fingerprint identity and CF0 parent maps."""

from __future__ import annotations


def lineage_mapping(source, target):
    """Return a lineage map, or None when the snapshots are independent."""

    if source.fingerprint == target.fingerprint:
        return {site.site_id: site.site_id for site in source.sites}, "identical_fingerprint"
    left, right = dict(source.provenance), dict(target.provenance)
    if right.get("parent_fingerprint") == source.fingerprint and "source_to_output" in right:
        return right["source_to_output"], "cf0_lineage"
    if left.get("parent_fingerprint") == target.fingerprint and "source_to_output" in left:
        return {value: key for key, value in left["source_to_output"].items()}, "inverse_cf0_lineage"
    return None
