"""Inspect molecule roles and stable sites on a scientific revision."""

from __future__ import annotations

from .cf0_sites import Identifier
from .contracts import Inputs, Parameters, Product


class MoleculeRole(Parameters):
    site: Identifier
    role: Identifier
    charge: int
    orbit: Identifier | None = None


class InventoryMember(Parameters):
    molecule_index: int
    representative_site: str
    formula: str
    known_charge: int | None
    sites: list[dict]


class InventoryReport(Parameters):
    molecules: list[InventoryMember]


def inventory(inputs: Inputs, _params: Parameters) -> Product:
    from molcrys_kit.constants.config import KEY_FORMAL_CHARGE, KEY_FORMAL_CHARGE_KNOWN

    by_molecule = [[] for _ in inputs.crystal.molecules]
    for site in inputs.snapshot.sites:
        by_molecule[site.molecule_index].append(
            {
                "site_id": site.site_id,
                "label": site.label,
                "symbol": site.symbol,
                "local_index": site.local_index,
            }
        )
    rows = []
    for i, (molecule, sites) in enumerate(zip(inputs.crystal.molecules, by_molecule)):
        known = molecule.arrays.get(KEY_FORMAL_CHARGE_KNOWN)
        charges = molecule.arrays.get(KEY_FORMAL_CHARGE)
        charge = getattr(getattr(molecule, "chemical_entity", None), "net_charge", None)
        if charge is None and charges is not None and known is not None and all(known):
            charge = int(sum(charges))
        rows.append(
            {
                "molecule_index": i,
                "representative_site": sites[0]["site_id"],
                "formula": molecule.get_chemical_formula(),
                "known_charge": charge,
                "sites": sites,
            }
        )
    return Product({"molecules": rows})
