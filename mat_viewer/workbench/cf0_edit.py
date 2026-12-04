"""Mapped CF0 substitution of a selected role, orbit or site set."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .cf0_budget import check_budget
from .cf0_inventory import MoleculeRole
from .cf0_sites import Identifier, Placement, Seed, policy_and_mapping
from .contracts import Parameters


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


def apply_edit(inputs, args, source, target):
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
    check_budget(inputs, result_sites, [args.placement])
    placement, pairs = policy_and_mapping(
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


def chemical_edit(inputs, args):
    from .cf0_archive import write_cf0_product

    return write_cf0_product(inputs, args, apply_edit)
