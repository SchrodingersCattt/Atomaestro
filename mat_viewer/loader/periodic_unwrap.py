"""Compatibility path for the molecule-image helper.

The implementation lives in :mod:`mat_viewer.structure.periodic_unwrap`, below
both the loader and scene assembly, so scene assembly can rebuild continuous
molecule images without importing the loader.
"""

from __future__ import annotations

from ..structure.periodic_unwrap import molecule_members, unwrap_from_bond_records

__all__ = ["molecule_members", "unwrap_from_bond_records"]
