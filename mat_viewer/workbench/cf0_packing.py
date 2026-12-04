"""Transfer a composition into a template packing with declared assignments."""

from __future__ import annotations

from pydantic import Field

from .cf0_budget import check_budget
from .cf0_inventory import MoleculeRole
from .cf0_sites import Identifier, Placement, Point, Seed, SelectionError, policy_and_mapping
from .contracts import Parameters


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


def apply_transfer(inputs, args, template, comp):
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
            raise SelectionError("placement exemplar and declared role disagree")
        template_members = [k for k, r in enumerate(template_inv.roles) if r == role]
        if ti is None and template_members:
            raise SelectionError("an occupied role needs a template exemplar")
        template.check_role_order(template_members, ti)
        placements[role], mappings[role] = policy_and_mapping(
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
        raise SelectionError(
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
    check_budget(
        inputs,
        inputs.target_snapshot.n_sites,
        [p.placement for p in args.role_placements.values()],
    )
    return transfer_packing(inputs.target, inputs.crystal, plan, seed=args.seed)


def packing_transfer(inputs, args):
    from .cf0_archive import write_cf0_product

    return write_cf0_product(inputs, args, apply_transfer)
