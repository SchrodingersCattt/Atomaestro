"""Caller-supplied source to target site pairs."""

from __future__ import annotations


def explicit_mapping(site_map: dict[str, str] | None):
    if not site_map:
        raise ValueError("site_map must contain at least one explicit pair")
    return dict(site_map), "explicit"
