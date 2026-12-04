"""Revision-local site selectors, declared inventories and placement maps."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from .cf0_budget import MAX_ORIENTATION_SAMPLES
from .contracts import Parameters


Identifier = Annotated[str, Field(min_length=1)]
Seed = Annotated[int, Field(ge=0)]
Point = Annotated[list[float], Field(min_length=3, max_length=3)]


class SelectionError(ValueError):
    """A revision-local selector or declared inventory cannot identify the request."""


class Placement(Parameters):
    source_anchor: Identifier = Field(
        description="Source site ID or the explicit value 'com'."
    )
    target_anchor: Identifier = Field(description="Replacement site ID or 'com'.")
    orientation: Literal["mapped", "sample"] = "sample"
    samples: int = Field(default=16, ge=1, le=MAX_ORIENTATION_SAMPLES)
    clash_scale: float = Field(default=1.0, gt=0)


class Sites:
    def __init__(self, snapshot, crystal):
        self.by_id = {site.site_id: site for site in snapshot.sites}
        self.crystal = crystal

    def get(self, site):
        if site not in self.by_id:
            raise SelectionError(f"unknown site ID {site!r}")
        return self.by_id[site]

    def mol(self, site):
        return self.get(site).molecule_index

    def local(self, site, molecule):
        record = self.get(site)
        if record.molecule_index != molecule:
            raise SelectionError(f"site {site!r} is outside the selected molecule")
        return record.local_index

    def indices(self, sites):
        indices = [self.mol(site) for site in sites]
        if len(set(indices)) != len(indices):
            raise SelectionError(
                "select each molecule using exactly one representative site"
            )
        return tuple(indices)

    def inventory(self, rows):
        from molcrys_kit.operations.chemical_edit import CrystalInventory

        by_molecule = dict(zip(self.indices([r.site for r in rows]), rows))
        if set(by_molecule) != set(range(len(self.crystal.molecules))):
            raise SelectionError(
                "declare exactly one role and integral charge for every input molecule"
            )
        ordered = [by_molecule[i] for i in range(len(by_molecule))]
        orbits = [r.orbit for r in ordered]
        if any(orbits) and not all(orbits):
            raise SelectionError(
                "declare an orbit for every molecule when using declared orbit IDs"
            )
        return CrystalInventory(
            tuple(r.role for r in ordered),
            tuple(r.charge for r in ordered),
            tuple(orbits) if any(orbits) else (),
        )

    def check_role_order(self, ids, exemplar):
        """One MCK role edit applies the same local mapping to each selected molecule."""
        if not ids:
            return
        if exemplar not in ids:
            raise SelectionError(
                "the exemplar must belong to the selected role, sites or orbit"
            )
        if len(ids) == 1:
            return
        molecules = self.crystal.molecules
        prototype = molecules[exemplar]
        symbols = prototype.get_chemical_symbols()
        edges = {tuple(sorted((a, b))) for a, b in prototype.get_graph().edges()}
        for i in ids:
            current = molecules[i]
            if (
                current.get_chemical_symbols() != symbols
                or {tuple(sorted((a, b))) for a, b in current.get_graph().edges()}
                != edges
            ):
                raise SelectionError(
                    "selected role has differing local atom order/topology; select individual sites"
                )


def policy_and_mapping(source, target, source_mol, target_mol, policy, site_map):
    from molcrys_kit.operations.chemical_edit import (
        ChemicalAtomMapping,
        PlacementPolicy,
    )

    source_anchor = (
        "com"
        if policy.source_anchor == "com"
        else source.local(policy.source_anchor, source_mol)
    )
    target_anchor = (
        "com"
        if policy.target_anchor == "com"
        else target.local(policy.target_anchor, target_mol)
    )
    pairs = [
        (source.local(s, source_mol), target.local(t, target_mol))
        for s, t in site_map.items()
    ]
    placement = PlacementPolicy(
        source_anchor,
        target_anchor,
        policy.orientation,
        policy.samples,
        policy.clash_scale,
    )
    return placement, ChemicalAtomMapping(tuple(pairs))
