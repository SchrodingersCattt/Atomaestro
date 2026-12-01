"""Translate stable site selectors into MCK's declared reactive-path model."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from .contracts import Parameters
from .path_records import RigidOptions, endpoint_map, export_path


class Group(Parameters):
    sites: list[str] = Field(min_length=1)
    name: str | None = None
    unwrap_mode: Literal["auto", "bond_walk", "as_provided"] = "auto"
    product_image: Annotated[list[int], Field(min_length=3, max_length=3)] | None = None


class Change(Parameters):
    sites: Annotated[list[str], Field(min_length=2, max_length=2)]
    reactant_bonded: bool
    product_bonded: bool


class Arc(Parameters):
    site: str
    pivot: str


class ReactiveOptions(RigidOptions):
    site_map: dict[str, str]
    rigid_groups: list[Group] = Field(default_factory=list)
    bond_changes: list[Change] = Field(default_factory=list)
    free_atom_arcs: list[Arc] = Field(default_factory=list)
    rigid_fit_tolerance_A: float = Field(default=1.0e-5, gt=0)
    bond_scale: float = Field(default=1.0, gt=0)


def reactive_path(inputs, options):
    from molcrys_kit.operations import (
        BondChange,
        FreeAtomArc,
        ReactivePathConfig,
        RigidGroup,
        interpolate_reactive_path,
    )

    order, policy = endpoint_map(inputs, options, reactive=True)
    indices = {s.site_id: s.global_index for s in inputs.snapshot.sites}
    if len(indices) ** 2 * options.n_images > 2_000_000:
        raise ValueError(
            "reactive contact diagnostics exceed two million atom-pair/images"
        )

    def index(site_id):
        if site_id not in indices:
            raise ValueError(f"unknown reactant site ID {site_id!r}")
        return indices[site_id]

    groups = [
        RigidGroup(tuple(map(index, g.sites)), name=g.name, unwrap_mode=g.unwrap_mode)
        for g in options.rigid_groups
    ]
    changes = [
        BondChange(*[index(s) for s in c.sites], c.reactant_bonded, c.product_bonded)
        for c in options.bond_changes
    ]
    arcs = [FreeAtomArc(index(a.site), index(a.pivot)) for a in options.free_atom_arcs]
    reverse = {b: a for a, b in options.site_map.items()}
    start_edges = {
        tuple(sorted((e.left_site_id, e.right_site_id))) for e in inputs.snapshot.bonds
    }
    end_edges = {
        tuple(sorted((reverse[e.left_site_id], reverse[e.right_site_id])))
        for e in inputs.target_snapshot.bonds
    }
    requested = {
        tuple(sorted(c.sites)): (c.reactant_bonded, c.product_bonded)
        for c in options.bond_changes
    }
    expected = {
        pair: (pair in start_edges, pair in end_edges)
        for pair in start_edges ^ end_edges
    }
    if requested != expected:
        raise ValueError(
            "declare each MCK endpoint bond change with its actual reactant and product states"
        )
    config = ReactivePathConfig(
        method=options.method,
        n_images=options.n_images,
        bond_scale=options.bond_scale,
        endpoint_tolerance_A=options.endpoint_tolerance_A,
        rigid_fit_tolerance_A=options.rigid_fit_tolerance_A,
    )
    result = interpolate_reactive_path(
        inputs.crystal,
        inputs.target,
        product_index_by_reactant=order,
        rigid_groups=groups,
        rigid_group_image_shifts=[g.product_image for g in options.rigid_groups],
        bond_changes=changes,
        free_atom_arcs=arcs,
        config=config,
    )
    return export_path(
        inputs,
        options,
        order,
        policy,
        options.method,
        result.images,
        result.metadata,
        reactive=result,
    )
