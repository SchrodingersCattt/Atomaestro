"""Finite coordination clusters, whole-molecule cuts and complementary void partitions."""

from __future__ import annotations

import math
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

import numpy as np
from pydantic import Field, model_validator

from ..effects.errors import ValidationError
from ..operations.budgets import MAX_PRODUCT_SITES, MAX_SHAPE_UNITS
from ..structure.snapshot import crystal_from_molecules, molecule_from_spec
from .construction import (
    consume_lineage,
    member,
    preserved_ids,
    product,
    require_molecular,
    require_periodic,
    site,
    spec,
    tagged_copy,
)
from .contracts import Parameters
from .structural_edits import Image, Positive, Vector


class Sphere(Parameters):
    kind: Literal["sphere"]
    radius: float = Field(gt=0, description="Radius in angstrom")


class Box(Parameters):
    kind: Literal["box"]
    size: Vector


class Ellipsoid(Parameters):
    kind: Literal["ellipsoid"]
    semi_axes: Vector


class Cylinder(Parameters):
    kind: Literal["cylinder"]
    radius: float = Field(gt=0)
    height: float = Field(gt=0)
    axis: Literal["x", "y", "z"] | Vector = "z"


class ThroughCylinder(Parameters):
    kind: Literal["through_cylinder"]
    radius: float = Field(gt=0)
    direction_hkl: Image


class Bfdh(Parameters):
    kind: Literal["bfdh"]
    max_dimension: float = Field(gt=0)
    max_index: int = Field(default=2, ge=1, le=6)


class Region(Parameters):
    shape: Annotated[
        Sphere | Box | Ellipsoid | Cylinder | ThroughCylinder | Bfdh,
        Field(discriminator="kind"),
    ]
    center_site_id: str | None = None
    center_image: Image = [0, 0, 0]
    center_frac: Vector | None = None
    center_A: Vector | None = None
    target_units: Positive | None = None

    @model_validator(mode="after")
    def one_center(self):
        if (
            sum(
                x is not None
                for x in (self.center_site_id, self.center_frac, self.center_A)
            )
            > 1
        ):
            raise ValueError(
                "select at most one of center_site_id, center_frac and center_A"
            )
        if any(self.center_image) and self.center_site_id is None:
            raise ValueError("center_image requires a center_site_id")
        return self


class Nano(Region):
    topology_unit: Literal["molecule", "unit_cell"] = "molecule"
    center_kind: Literal["centroid", "com"] = "centroid"
    vacuum: float = Field(default=3.0, ge=0)


class Void(Region):
    hit_mode: Literal["centroid", "any_atom", "all_atoms"] = "centroid"
    target_spec: dict[str, Positive] | None = None
    boundary_policy: Literal["inside", "cover"] = "inside"
    periodic_images: bool = True
    species_charge_map: dict[str, float] | None = None


class CappedCluster(Parameters):
    seed_site_id: str
    mode: Literal["bond_shells", "rcut"] = "bond_shells"
    rcut: float | None = Field(default=None, gt=0)
    max_atoms: int = Field(default=500, ge=1, le=2_000)
    freeze_shell: Literal[0, 1, 2] = 1
    cut_cc_bonds: list[Annotated[list[str], Field(min_length=2, max_length=2)]] = []
    cap_distance: float | None = Field(default=None, gt=0)
    stop_at_non_seed_metals: bool = True

    @model_validator(mode="after")
    def mode_arguments(self):
        if (self.mode == "rcut") != (self.rcut is not None):
            raise ValueError("supply rcut only for radial mode")
        if self.mode == "rcut" and self.cut_cc_bonds:
            raise ValueError("explicit C–C cuts apply only to bond_shells")
        return self


def _region(inputs, params):
    from molcrys_kit.operations import ImplicitShape

    require_periodic(inputs)
    require_molecular(inputs)
    options = params.shape.model_dump(exclude={"kind"})
    if isinstance(params.shape, Bfdh):
        shape = ImplicitShape.bfdh(inputs.crystal, **options)
    elif isinstance(params.shape, ThroughCylinder):
        shape = ImplicitShape.through_cylinder(
            lattice=inputs.crystal.lattice, **options
        )
    else:
        shape = getattr(ImplicitShape, params.shape.kind)(**options)
    lattice = np.asarray(inputs.snapshot.lattice)
    center = params.center_A
    if params.center_site_id is not None:
        anchor = site(inputs.snapshot, params.center_site_id)
        center = (
            np.asarray(anchor.cartesian) + np.asarray(params.center_image) @ lattice
        )
    width = np.diff(shape.bounds, axis=1).ravel() @ np.abs(np.linalg.inv(lattice))
    # The number of lattice images of each point in a closed fractional
    # interval is bounded by floor(width)+1 on each axis.
    images = math.prod(math.floor(float(extent)) + 1 for extent in width)
    source_span = np.ptp([s.fractional for s in inputs.snapshot.sites], axis=0)
    grid_upper = math.prod(math.ceil(float(extent)) + 2 for extent in width + source_span)
    if grid_upper * inputs.snapshot.n_sites > MAX_SHAPE_UNITS:
        raise ValidationError(
            "shape covers too many source images for interactive construction"
        )
    if isinstance(params, Nano):
        if params.target_units is None:
            bound = images * inputs.snapshot.n_sites
        else:
            unit_size = (
                inputs.snapshot.n_sites
                if params.topology_unit == "unit_cell"
                else max(map(len, inputs.crystal.molecules))
            )
            bound = params.target_units * unit_size
        if bound > MAX_PRODUCT_SITES:
            raise ValidationError(
                "nanocluster exceeds the interactive output site budget"
            )
    return shape, {"center": center, "center_frac": params.center_frac}


def nanocluster(inputs, params):
    from molcrys_kit.operations import carve_nanocluster

    shape, center = _region(inputs, params)
    source, lineage = tagged_copy(inputs.crystal)
    result = carve_nanocluster(
        source,
        shape,
        **center,
        topology_unit=params.topology_unit,
        center_kind=params.center_kind,
        target_units=params.target_units,
        vacuum=params.vacuum,
    )
    source_ids = consume_lineage(result, lineage)
    audit = result.metadata["nanocluster"]
    candidate, report = member(
        inputs, "Finite nanocluster", result, source_ids, audit, whole_molecules=True,
        image_shifts=_source_images(inputs, result, source_ids, audit["output_shift_A"]),
    )
    return product([(candidate, report)])


def _source_images(inputs, crystal, source_ids, output_shift):
    """Recover reported atom copies in the parent cell using explicit lineage."""
    by_id = {s.site_id: s for s in inputs.snapshot.sites}
    inverse = np.linalg.inv(inputs.snapshot.lattice)
    images = []
    for source, record in zip(source_ids, crystal.get_site_records(), strict=True):
        origin = by_id.get(source)
        if origin is None:
            images.append((0, 0, 0))
            continue
        delta = (
            np.asarray(record.cartesian_position_A) - output_shift - origin.cartesian
        )
        fractional = delta @ inverse
        image = np.rint(fractional).astype(int)
        if not np.allclose(image, fractional, rtol=0, atol=1e-7):
            raise ValidationError(
                "mapped carved site does not coincide with a parent lattice image"
            )
        images.append(image.tolist())
    return images


def partition(inputs, kept, removed, operation):
    kept_ids, removed_ids = preserved_ids(kept), preserved_ids(removed)
    if set(kept_ids) & set(removed_ids) or set(kept_ids + removed_ids) != {
        s.site_id for s in inputs.snapshot.sites
    }:
        raise ValidationError(
            "upstream molecule partition did not conserve source identities"
        )
    evidence = kept.metadata[operation]
    return product(
        [
            member(
                inputs,
                "Periodic remainder",
                kept,
                kept_ids,
                {**evidence, "partition": "kept"},
                whole_molecules=True,
            ),
            member(
                inputs,
                "Removed molecules",
                removed,
                removed_ids,
                {**evidence, "partition": "removed"},
                whole_molecules=True,
            ),
        ]
    )


def void(inputs, params):
    from molcrys_kit.operations import carve_void

    shape, center = _region(inputs, params)
    kept, removed = carve_void(
        inputs.crystal,
        shape,
        **center,
        hit_mode=params.hit_mode,
        target_spec=params.target_spec,
        target_units=params.target_units,
        boundary_policy=params.boundary_policy,
        periodic_images=params.periodic_images,
        species_charge_map=params.species_charge_map,
        return_removed_cluster=True,
    )
    return partition(inputs, kept, removed, "void")


def capped_cluster(inputs, params):
    from molcrys_kit.io import write_xyz_with_freeze
    from molcrys_kit.operations import carve_cluster

    require_periodic(inputs)
    if any(s.occupancy != 1.0 or s.disorder_group for s in inputs.snapshot.sites):
        raise ValidationError(
            "a capped coordination cluster requires an ordered source revision"
        )
    seed = site(inputs.snapshot, params.seed_site_id)
    cuts = [
        (site(inputs.snapshot, a).global_index, site(inputs.snapshot, b).global_index)
        for a, b in params.cut_cc_bonds
    ]
    clusters = carve_cluster(
        inputs.crystal,
        seed=seed.global_index,
        mode=params.mode,
        rcut=params.rcut,
        max_atoms=params.max_atoms,
        cut_cc_bonds=cuts,
        freeze_shell=params.freeze_shell,
        cap_distance=params.cap_distance,
        stop_at_non_seed_metals=params.stop_at_non_seed_metals,
        parent_label=inputs.snapshot.fingerprint,
    )
    if len(clusters) != 1:
        raise ValidationError("a single source seed must produce one cluster")
    cluster = clusters[0]
    if len(cluster) > params.max_atoms:
        raise ValidationError("the capped cluster exceeds max_atoms")
    audit = cluster.provenance.to_dict()
    by_index = {s.global_index: s for s in inputs.snapshot.sites}
    caps = set(cluster.cap_local_indices)
    parents = iter(by_index[i] for i in audit["kept_global_indices"])
    origins = [None if i in caps else next(parents) for i in range(len(cluster))]
    ids = [s.site_id if s else None for s in origins]
    output_ids = [
        s.site_id if s else f"cap:{seed.site_id}:{i}" for i, s in enumerate(origins)
    ]
    labels = [s.label if s else f"Hcap{i + 1}" for i, s in enumerate(origins)]
    molecule = molecule_from_spec(
        cluster.get_chemical_symbols(),
        cluster.positions,
        lattice=inputs.crystal.lattice,
        pbc=(False,) * 3,
        labels=labels,
        site_ids=output_ids,
    )
    molecule.graph.remove_edges_from(list(molecule.graph.edges))
    molecule.graph.add_edges_from(cluster.graph.edges(data=True))
    result = crystal_from_molecules(
        inputs.crystal.lattice,
        [molecule],
        pbc=(False,) * 3,
        metadata={"cluster": audit},
    )
    with TemporaryDirectory() as scratch:
        xyz = Path(scratch) / "cluster.xyz"
        sidecar = Path(write_xyz_with_freeze(cluster, str(xyz)))
        files = {
            "cluster.xyz": xyz.read_bytes(),
            "cluster.json": sidecar.read_bytes(),
            "convention.txt": (audit["convention_reference"] + "\n").encode("utf-8"),
        }
    candidate, report = member(
        inputs, "Coordination cluster", result, ids, audit,
        image_shifts=_source_images(inputs, result, ids, np.zeros(3)),
    )
    return product([(candidate, report)], files=files)


SPECS = (
    spec(
        "carve_cluster",
        "Carve a coordination cluster",
        "Structure",
        CappedCluster,
        capped_cluster,
        required=(
            "molcrys_kit.operations.carve_cluster",
            "molcrys_kit.io.write_xyz_with_freeze",
        ),
    ),
    spec(
        "carve_nanocluster",
        "Carve a complete-molecule nanocluster",
        "Structure",
        Nano,
        nanocluster,
        required=("molcrys_kit.operations.carve_nanocluster",),
    ),
    spec(
        "carve_void",
        "Carve a stoichiometric void",
        "StructureSet",
        Void,
        void,
        required=("molcrys_kit.operations.carve_void",),
    ),
)
