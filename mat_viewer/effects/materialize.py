"""In-memory bridge between MolCrysKit crystals and MatterVis bundles.

This path does not write a temporary CIF. Site records already produced
by MolCrysKit are projected into the loader, and ``analyze_crystal``
reads that same crystal instead of perceiving a second bond graph from
rendered spheres.
"""

from __future__ import annotations

from typing import Any

from ..structure.snapshot import crystal_from_molecules, molecule_from_spec, molecule_without_locals, replace_symbols


def raw_atoms_from_crystal(crystal) -> list[dict[str, Any]]:
    """Return loader atom dicts from MolCrysKit's public site records."""

    from ..structure.cif_parse import _raw_atoms_from_crystal

    return [dict(atom) for atom in _raw_atoms_from_crystal(crystal)]


def loaded_crystal_from_crystal(
    crystal,
    *,
    name: str,
    title: str | None = None,
    source: str = "operation",
):
    """Build a render bundle from an existing crystal without a CIF round-trip."""

    from ..loader.bundle_builder import loaded_crystal_from_crystal as project

    return project(crystal, name=name, title=title, source=source)


__all__ = [
    "crystal_from_molecules",
    "loaded_crystal_from_crystal",
    "molecule_from_spec",
    "molecule_without_locals",
    "raw_atoms_from_crystal",
    "replace_symbols",
]
