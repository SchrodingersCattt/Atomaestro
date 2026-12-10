"""Viewer-side compensations for MolCrysKit 0.9.0.

These helpers are not chemistry. They cover gaps in the pinned MolCrysKit
public surface. Each record names the pin, the defect, and when the helper
can be deleted. No numbered upstream issue is recorded in this repository.
"""

from __future__ import annotations

from .bonds import rewrite_reoriented_bond_records
from .chain_request import load_periodic_chain_request
from .graph_symbols import patch_graph_node_symbols
from .isomorphism import assert_unique_symbol_isomorphism
from .registry import (
    PIN,
    SUPPORTED_RELEASES,
    WORKAROUNDS,
    MolCrysKitCompatibilityError,
    Workaround,
    require_supported_molcryskit,
)

__all__ = [
    "PIN",
    "SUPPORTED_RELEASES",
    "WORKAROUNDS",
    "MolCrysKitCompatibilityError",
    "Workaround",
    "require_supported_molcryskit",
    "assert_unique_symbol_isomorphism",
    "load_periodic_chain_request",
    "patch_graph_node_symbols",
    "rewrite_reoriented_bond_records",
]
