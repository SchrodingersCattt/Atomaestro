"""Bridge scoped, stable site selections to MolCrysKit's frozen CF0 writer."""

from __future__ import annotations

from math import ceil, isfinite, prod
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Any, Literal

import numpy as np
from pydantic import Field

from ..effects.crystal_codec import encode_json as encoded
from .contracts import Capability, Inputs, Parameters, Product, structure_outcome


Identifier = Annotated[str, Field(min_length=1)]
Seed = Annotated[int, Field(ge=0)]
Point = Annotated[list[float], Field(min_length=3, max_length=3)]
MAX_ORIENTATION_SAMPLES = 256
MAX_SITE_TRIALS = 2_000_000


class MoleculeRole(Parameters):
    site: Identifier
    role: Identifier
    charge: int
    orbit: Identifier | None = None


class Placement(Parameters):
    source_anchor: Identifier = Field(
        description="Source site ID or the explicit value 'com'."
    )
    target_anchor: Identifier = Field(description="Replacement site ID or 'com'.")
    orientation: Literal["mapped", "sample"] = "sample"
    samples: int = Field(default=16, ge=1, le=MAX_ORIENTATION_SAMPLES)
    clash_scale: float = Field(default=1.0, gt=0)


class EditOptions(Parameters):
    inventory: list[MoleculeRole]
    source_site: Identifier = Field(
        description="Any site in the exemplar molecule being replaced."
    )
    replacement_site: Identifier = Field(
        description="Any site in the replacement molecule in the target."
    )
    source_formula: Identifier
    source_charge: int
    target_charge: int
    scope: Literal["role", "sites", "orbit"] = "role"
    role: Identifier | None = None
    sites: list[Identifier] = Field(
        default_factory=list,
        description="One representative of each selected molecule.",
    )
    placement: Placement
    mapping: dict[Identifier, Identifier] = Field(
        description="Retained source site ID to replacement site ID."
    )
    seed: Seed
    expected_charge: int | None = None
    expected_formula: dict[str, int] | None = None


class RolePlacement(Parameters):
    template_site: Identifier | None = Field(
        default=None, description="Omit for an insertion-only role."
    )
    composition_site: Identifier
    placement: Placement
    mapping: dict[Identifier, Identifier] = Field(default_factory=dict)


class Insertion(Parameters):
    composition_site: Identifier
    fractional_anchor: Point


class Stoichiometry(Parameters):
    vacant_template_sites: list[Identifier] = Field(default_factory=list)
    insertions: list[Insertion] = Field(default_factory=list)


class PackingOptions(Parameters):
    template_inventory: list[MoleculeRole]
    composition_inventory: list[MoleculeRole]
    role_placements: dict[Identifier, RolePlacement]
    site_mapping: dict[Identifier, Identifier] = Field(
        description="Composition representative site ID to template representative site ID for each occupied site."
    )
    stoichiometry: Stoichiometry | None = None
    expected_charge: int | None = None
    expected_formula: dict[str, int] | None = None
    seed: Seed


class InventoryMember(Parameters):
    molecule_index: int
    representative_site: str
    formula: str
    known_charge: int | None
    sites: list[dict]


class InventoryReport(Parameters):
    molecules: list[InventoryMember]


class CF0Report(Parameters):
    stage: Literal["CF0"]
    outcome: Literal["CONSTRUCTED"]
    reason: str | None
    provenance: dict[str, Any]
    parent_mapping: dict[str, str]
    inventory: dict


class RefusedCF0(CF0Report):
    outcome: Literal["INCOMPATIBLE", "CLASH", "RESOURCE_LIMIT"]
    inventory: None


class _SelectionError(ValueError):
    """A revision-local selector or declared inventory cannot identify the request."""


class _LimitError(ValueError):
    """The interactive worker would exceed its placement budget."""


def _check_budget(inputs, sites, policies):
    from molcrys_kit.constants import get_atomic_radius, has_atomic_radius

    samples = max(
        (p.samples if p.orientation == "sample" else 1 for p in policies), default=1
    )
    if sites * samples > MAX_SITE_TRIALS:
        raise _LimitError(
            "output size and orientation samples exceed the two-million site-trial budget"
        )
    elements = set(inputs.snapshot.species_counts) | set(
        inputs.target_snapshot.species_counts
    )
    radius = max(
        (get_atomic_radius(e) for e in elements if has_atomic_radius(e)), default=0.0
    )
    cutoff = 2 * radius * max((p.clash_scale for p in policies), default=1.0)
    cell = np.asarray(inputs.snapshot.lattice)
    if not np.any(inputs.snapshot.pbc) or not np.linalg.det(cell):
        return
    reciprocal = np.linalg.norm(np.linalg.inv(cell), axis=0)[
        np.asarray(inputs.snapshot.pbc)
    ]
    if not isfinite(cutoff) or any(
        cutoff > MAX_SITE_TRIALS / span for span in reciprocal
    ):
        raise _LimitError("periodic clash search exceeds the site-image budget")
    if (
        sites * prod(2 * ceil(cutoff * span) + 1 for span in reciprocal)
        > MAX_SITE_TRIALS
    ):
        raise _LimitError(
            "periodic clash search exceeds the two-million site-image budget"
        )


class _Sites:
    def __init__(self, snapshot, crystal):
        self.by_id = {site.site_id: site for site in snapshot.sites}
        self.crystal = crystal

    def get(self, site):
        if site not in self.by_id:
            raise _SelectionError(f"unknown site ID {site!r}")
        return self.by_id[site]

    def mol(self, site):
        return self.get(site).molecule_index

    def local(self, site, molecule):
        record = self.get(site)
        if record.molecule_index != molecule:
            raise _SelectionError(f"site {site!r} is outside the selected molecule")
        return record.local_index

    def indices(self, sites):
        indices = [self.mol(site) for site in sites]
        if len(set(indices)) != len(indices):
            raise _SelectionError(
                "select each molecule using exactly one representative site"
            )
        return tuple(indices)

    def inventory(self, rows):
        from molcrys_kit.operations.chemical_edit import CrystalInventory

        by_molecule = dict(zip(self.indices([r.site for r in rows]), rows))
        if set(by_molecule) != set(range(len(self.crystal.molecules))):
            raise _SelectionError(
                "declare exactly one role and integral charge for every input molecule"
            )
        ordered = [by_molecule[i] for i in range(len(by_molecule))]
        orbits = [r.orbit for r in ordered]
        if any(orbits) and not all(orbits):
            raise _SelectionError(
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
            raise _SelectionError(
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
                raise _SelectionError(
                    "selected role has differing local atom order/topology; select individual sites"
                )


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


def _policy_and_mapping(source, target, source_mol, target_mol, policy, site_map):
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


def _edit(inputs, args, source, target):
    from molcrys_kit.operations.chemical_edit import (
        ChemicalEdit,
        CrystalEditSpec,
        apply_chemical_edit,
    )

    roles = source.inventory(args.inventory)
    i, j = source.mol(args.source_site), target.mol(args.replacement_site)
    requested = source.indices(args.sites)
    if args.scope == "role":
        selected = [k for k, name in enumerate(roles.roles) if name == args.role]
    elif args.scope == "orbit":
        orbits = roles.orbit_ids or tuple(
            m.info.get("forward_pose_index") for m in source.crystal.molecules
        )
        selected_orbits = {orbits[k] for k in requested}
        selected = [
            k
            for k, orbit in enumerate(orbits)
            if orbit is not None and orbit in selected_orbits
        ]
    else:
        selected = requested
    source.check_role_order(selected, i)
    result_sites = inputs.snapshot.n_sites + sum(
        len(inputs.target.molecules[j]) - len(inputs.crystal.molecules[k])
        for k in selected
    )
    _check_budget(inputs, result_sites, [args.placement])
    placement, pairs = _policy_and_mapping(
        source, target, i, j, args.placement, args.mapping
    )
    edit = ChemicalEdit(
        inputs.target.molecules[j],
        args.source_formula,
        args.source_charge,
        args.target_charge,
        placement,
        pairs,
    )
    spec = CrystalEditSpec(
        edit,
        scope=args.scope,
        role=args.role,
        indices=requested,
        expected_charge=args.expected_charge,
        expected_formula=args.expected_formula,
    )
    return apply_chemical_edit(inputs.crystal, roles, spec, seed=args.seed)


def _transfer(inputs, args, template, comp):
    from molcrys_kit.operations.chemical_edit import (
        MoleculeInsertion,
        PackingTransferPlan,
        StoichiometryPolicy,
        transfer_packing,
    )

    template_inv = template.inventory(args.template_inventory)
    comp_inv = comp.inventory(args.composition_inventory)
    placements, mappings = {}, {}
    for role, row in args.role_placements.items():
        ti = template.mol(row.template_site) if row.template_site else None
        ci = comp.mol(row.composition_site)
        comp.check_role_order(
            [k for k, r in enumerate(comp_inv.roles) if r == role], ci
        )
        if comp_inv.roles[ci] != role or (
            ti is not None and template_inv.roles[ti] != role
        ):
            raise _SelectionError("placement exemplar and declared role disagree")
        template_members = [k for k, r in enumerate(template_inv.roles) if r == role]
        if ti is None and template_members:
            raise _SelectionError("an occupied role needs a template exemplar")
        template.check_role_order(template_members, ti)
        placements[role], mappings[role] = _policy_and_mapping(
            template, comp, ti, ci, row.placement, row.mapping
        )
    occupied = tuple(
        (comp.mol(c), template.mol(t)) for c, t in args.site_mapping.items()
    )
    policy = None
    if args.stoichiometry is not None:
        vacancies = template.indices(args.stoichiometry.vacant_template_sites)
        additions = tuple(
            MoleculeInsertion(
                comp.mol(item.composition_site), tuple(item.fractional_anchor)
            )
            for item in args.stoichiometry.insertions
        )
        policy = StoichiometryPolicy(vacancies, additions)
    if not occupied and (
        policy is None or len(policy.vacant_sites) != len(template_inv.roles)
    ):
        # MCK's optional automatic role pairing uses molecule order. The workbench
        # accepts only declared assignments for this two-crystal operation.
        raise _SelectionError(
            "declare the composition-to-template mapping of occupied sites"
        )
    plan = PackingTransferPlan(
        comp_inv,
        template_inv,
        placements,
        mappings,
        occupied,
        args.expected_charge,
        args.expected_formula,
        policy,
    )
    _check_budget(
        inputs,
        inputs.target_snapshot.n_sites,
        [p.placement for p in args.role_placements.values()],
    )
    return transfer_packing(inputs.target, inputs.crystal, plan, seed=args.seed)


def _cf0(inputs, args, operation):
    from molcrys_kit.operations.chemical_edit import write_cf0

    source, target = (
        _Sites(inputs.snapshot, inputs.crystal),
        _Sites(inputs.target_snapshot, inputs.target),
    )
    try:
        result = operation(inputs, args, source, target)
    except ValueError as error:
        status = "RESOURCE_LIMIT" if isinstance(error, _LimitError) else "INCOMPATIBLE"
        record = {
            "origin": "request_validation",
            "reason": str(error),
            "seed": args.seed,
            "source_fingerprint": inputs.snapshot.fingerprint,
            "target_fingerprint": inputs.target_snapshot.fingerprint,
        }
        data = {
            "stage": "CF0",
            "outcome": status,
            "reason": str(error),
            "provenance": record,
            "parent_mapping": {},
            "inventory": None,
        }
        return Product(
            data, files={"cf0/request-refusal.json": encoded(record)}, status="rejected"
        )
    record = result.provenance
    with TemporaryDirectory() as directory:
        files = {
            "cf0/" + path.name: path.read_bytes()
            for path in write_cf0(result, Path(directory)).values()
        }
    data = {
        "stage": "CF0",
        "outcome": result.status.value,
        "reason": record.get("reason"),
        "provenance": record,
        "parent_mapping": {},
        "inventory": None,
    }
    if result.crystal is None:
        return Product(data, files=files, status="rejected")
    # MCK deliberately gives created sites new IDs while preserving every retained ID.
    parents = {site.site_id for site in inputs.snapshot.sites}
    source_ids = [
        str(row.site_id) if row.site_id in parents else None
        for row in result.crystal.get_site_records()
    ]
    mapping = {site: site for site in source_ids if site is not None}
    data.update(
        parent_mapping=mapping,
        inventory={
            "roles": list(result.inventory.roles),
            "charges": list(result.inventory.charges),
            "orbit_ids": list(result.inventory.orbit_ids),
        },
    )
    provenance = {
        "stage": "CF0",
        "parent_fingerprint": inputs.snapshot.fingerprint,
        "source_to_output": mapping,
        "upstream_result_hash": record["result_hash"],
    }
    outcome = structure_outcome(
        result.crystal, inputs.snapshot, source_ids=source_ids, provenance=provenance
    )
    return Product(
        data, structures=[("Frozen CF0", outcome)], files=files, status="constructed"
    )


def chemical_edit(inputs, args):
    return _cf0(inputs, args, _edit)


def packing_transfer(inputs, args):
    return _cf0(inputs, args, _transfer)


_MCK = "molcrys_kit.operations.chemical_edit."
SPECS = (
    Capability(
        "structure_inventory",
        "Inspect molecule roles and stable sites",
        "AnalysisReport",
        Parameters,
        inventory,
        data_model=InventoryReport,
    ),
    Capability(
        "apply_chemical_edit",
        "Construct a mapped CF0 substitution",
        "Structure",
        EditOptions,
        chemical_edit,
        (_MCK + "apply_chemical_edit", _MCK + "write_cf0"),
        target_required=True,
        data_model=CF0Report, rejected_model=RefusedCF0,
    ),
    Capability(
        "transfer_packing",
        "Transfer a composition into template packing",
        "Structure",
        PackingOptions,
        packing_transfer,
        (_MCK + "transfer_packing", _MCK + "write_cf0"),
        target_required=True,
        data_model=CF0Report, rejected_model=RefusedCF0,
    ),
)
