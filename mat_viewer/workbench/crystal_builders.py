"""Miller termination sets, cell edits, molecule replacement and vacancies."""

from __future__ import annotations

from dataclasses import asdict
from hashlib import sha256
import math
from typing import Literal

import numpy as np
from pydantic import Field, model_validator

from ..effects.errors import ValidationError
from ..effects.lineage import attach_uniform_transform
from ..effects.site_geometry import _rotate_laboratory_arrays
from .carving import partition
from .construction import (
    MAX_PRODUCT_SITES,
    MAX_TERMINATIONS,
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
from .structural_edits import Basis, Image, Positive


class Surface(Parameters):
    miller: Image
    layers: Positive | None = None
    min_thickness: float | None = Field(default=None, gt=0)
    vacuum: float = Field(default=10.0, ge=0, description="Vacuum in angstrom")
    selection: Literal["all", "tasker_preferred", "by_index"] = "all"
    termination_indices: list[int] | None = None
    unique_terminations: Literal["topo", "none"] = "topo"
    termination_resolution: float | None = Field(default=None, gt=0)
    max_members: int = Field(default=16, ge=1, le=MAX_TERMINATIONS)
    symmetry_reduction: bool = False
    mol_charge_map: dict[str, int] | None = None
    correct_tasker2: bool = False

    @model_validator(mode="after")
    def validate_choices(self):
        if self.layers is not None and self.min_thickness is not None:
            raise ValueError("choose layers or min_thickness")
        if (self.selection == "by_index") != bool(self.termination_indices):
            raise ValueError("by_index requires explicit termination_indices")
        return self


class Reorient(Parameters):
    direction: Image
    target_axis: Literal["x", "y", "z"] = "z"
    reduce_2d: bool = True


class Cell(Parameters):
    matrix: Basis | None = None
    new_lattice: Basis | None = None
    position_mode: Literal["rigid_molecule", "affine"] = "rigid_molecule"
    wrap_mode: Literal["centroid", "atom", "none"] = "centroid"


class Vacancy(Parameters):
    species: dict[str, Positive] = Field(
        min_length=1, description="MCK topology-aware species IDs and counts"
    )
    seed_site_id: str | None = None
    random_seed: int = Field(default=0, ge=0)


class Replacement(Parameters):
    site_id: str = Field(
        description="Selects the host molecule containing this source site"
    )
    target_site_id: str = Field(
        description="Selects the replacement molecule in the second revision"
    )
    clash_threshold: float = Field(default=1.0, gt=0)
    align_method: Literal["com", "centroid"] = "com"


def _rotate_fields(crystal, row_rotation):
    rotation = np.asarray(row_rotation, dtype=float).T
    for molecule in crystal.molecules:
        _rotate_laboratory_arrays(molecule, range(len(molecule)), rotation)
    return tuple(tuple(float(v) for v in row) for row in rotation)


def surfaces(inputs, params):
    from molcrys_kit.operations import (
        enumerate_terminations,
        generate_slabs_with_terminations,
        get_surface_basis,
    )
    from molcrys_kit.utils.geometry import orient_lattice

    require_periodic(inputs)
    require_molecular(inputs)
    source, key = tagged_copy(inputs.crystal)
    miller = tuple(params.miller)
    basis = get_surface_basis(*miller, source.lattice)
    lattice, rotation = orient_lattice(basis.T @ source.lattice, target_axis=2)
    options = dict(
        unique_terminations=params.unique_terminations,
        termination_resolution=params.termination_resolution,
        symmetry_reduction=params.symmetry_reduction,
        mol_charge_map=params.mol_charge_map,
    )
    infos = enumerate_terminations(source, miller, **options)
    indices = {t.termination_index for t in infos}
    if params.termination_indices is not None:
        requested = set(params.termination_indices)
        if not requested <= indices or len(requested) != len(
            params.termination_indices
        ):
            raise ValidationError(
                "termination_indices must select distinct indices returned by MolCrysKit"
            )
        count = len(requested)
    elif params.selection == "tasker_preferred":
        count = sum(info.is_tasker_preferred for info in infos) or len(infos)
    else:
        count = len(infos)
    if not count:
        raise ValidationError("MolCrysKit found no surface terminations")
    if count > params.max_members:
        raise ValidationError(
            f"found {count} terminations; choose explicit indices within max_members"
        )
    layers = params.layers or (
        max(1, math.ceil(params.min_thickness / abs(lattice[2, 2])))
        if params.min_thickness
        else 1
    )
    if inputs.snapshot.n_sites * layers * count > MAX_PRODUCT_SITES:
        raise ValidationError(
            "the requested termination set exceeds the interactive site budget"
        )
    results = generate_slabs_with_terminations(
        source,
        miller,
        layers=layers,
        min_vacuum_size=params.vacuum,
        term_selection=params.selection,
        termination_indices=params.termination_indices,
        correct_tasker2=params.correct_tasker2,
        **options,
    )
    members = []
    for slab, info in results:
        source_ids = consume_lineage(slab, key)
        rotated = _rotate_fields(slab, rotation)
        evidence = {
            **asdict(info),
            "surface_basis": basis.tolist(),
            "rotation_row_matrix": rotation.tolist(),
            "layers": layers,
            "vacuum_A": params.vacuum,
        }
        candidate, report = member(
            inputs,
            f"Termination {info.termination_index}",
            slab,
            source_ids,
            evidence,
            whole_molecules=True,
        )
        attach_uniform_transform(candidate[1], inputs.snapshot, rotated)
        members.append((candidate, report))
    return product(members)


def reorient(inputs, params):
    from molcrys_kit.operations import reorient_crystal

    require_periodic(inputs)
    require_molecular(inputs)
    crystal, info = reorient_crystal(
        inputs.crystal, tuple(params.direction), params.target_axis, params.reduce_2d
    )
    rotated = _rotate_fields(crystal, info.rotation_matrix)
    _reorient_bond_records(inputs, crystal, info.rotation_matrix)
    candidate, report = member(
        inputs, "Reoriented cell", crystal, preserved_ids(crystal), asdict(info)
    )
    attach_uniform_transform(candidate[1], inputs.snapshot, rotated)
    return product([(candidate, report)])


def _reorient_bond_records(inputs, crystal, rotation):
    """Transform MCK's declared bonds and integer images into the new basis.

    MCK 0.9 retains the input Cartesian vectors in the legacy per-molecule
    bond records after reorientation. A boundary O–H vector must rotate
    with the sites. Use its original directed vector and identities.
    """
    from molcrys_kit.constants.config import KEY_IMAGE_SHIFT

    from ..structure.connectivity import BOND_IMAGE_RESIDUAL

    by_id = {s.site_id: s for s in crystal.get_site_records()}
    inverse = np.linalg.inv(crystal.lattice)
    for molecule in crystal.molecules:
        fractions = np.asarray(molecule.positions) @ inverse
        cells = np.floor(fractions + 1e-10).astype(int)
        molecule.set_array(KEY_IMAGE_SHIFT, cells)
        molecule.info["bond_records"] = []
    for bond in inputs.snapshot.bonds:
        left, right = by_id[bond.left_site_id], by_id[bond.right_site_id]
        mol = crystal.molecules[left.molecule_index]
        vector = np.asarray(bond.vector_A) @ rotation
        delta = (
            np.subtract(right.cartesian_position_A, left.cartesian_position_A) @ inverse
        )
        cells = mol.arrays[KEY_IMAGE_SHIFT]
        shift = (
            vector @ inverse
            - delta
            + cells[right.local_index]
            - cells[left.local_index]
        )
        image = np.rint(shift).astype(int)
        if not np.allclose(image, shift, atol=BOND_IMAGE_RESIDUAL, rtol=0):
            raise ValidationError(
                "the rotated source bond does not reach an integer image of its endpoint"
            )
        mol.info["bond_records"].append(
            {
                "left": left.global_index,
                "right": right.global_index,
                "vector": vector.tolist(),
                "right_image_shift": image.tolist(),
                "role": bond.role,
            }
        )
        if mol.graph.has_edge(left.local_index, right.local_index):
            mol.graph[left.local_index][right.local_index].update(
                vector=vector.copy(), image_shift=image, distance=bond.distance_A
            )


def transform_cell(inputs, params):
    require_periodic(inputs)
    crystal = inputs.crystal.transform_cell(**params.model_dump(exclude_none=True))
    return product(
        [
            member(
                inputs,
                "Transformed cell",
                crystal,
                preserved_ids(crystal),
                crystal.metadata["cell_transform"],
                compare_input=True,
            )
        ]
    )


def vacancy(inputs, params):
    from molcrys_kit.operations import generate_vacancy

    require_periodic(inputs)
    require_molecular(inputs)
    index = (
        site(inputs.snapshot, params.seed_site_id).molecule_index
        if params.seed_site_id
        else None
    )
    species = [
        {"species_id": name, "count": count} for name, count in params.species.items()
    ]
    kept, removed = generate_vacancy(
        inputs.crystal,
        species,
        seed_index=index,
        random_seed=params.random_seed,
        return_removed_cluster=True,
    )
    return partition(inputs, kept, removed, "vacancy")


def replacement(inputs, params):
    from molcrys_kit.constants.config import KEY_ATOM_ID
    from molcrys_kit.operations import replace_molecule

    require_molecular(inputs)
    host = site(inputs.snapshot, params.site_id).molecule_index
    donor = site(inputs.target_snapshot, params.target_site_id).molecule_index
    replacement = inputs.target.molecules[donor].copy()
    original = [str(v) for v in replacement.arrays[KEY_ATOM_ID]]
    # Imported crystals can both name their first atom atom~m0:a0. The
    # replacement belongs to the target, never to the deleted host sites.
    prefix = sha256(
        f"{inputs.target_snapshot.fingerprint}/{params.site_id}".encode()
    ).hexdigest()
    replacement.set_array(KEY_ATOM_ID, None)
    replacement.set_array(
        KEY_ATOM_ID, np.array([f"replacement:{prefix}:{s}" for s in original])
    )
    crystal = replace_molecule(
        inputs.crystal,
        host,
        replacement,
        clash_threshold=params.clash_threshold,
        max_rotation_attempts=0,
        align_method=params.align_method,
    )
    records = crystal.get_site_records()
    parents = [None if r.molecule_index == host else str(r.site_id) for r in records]
    transferred = [
        {"output_site_id": str(r.site_id), "target_site_id": original[r.local_index]}
        for r in records
        if r.molecule_index == host
    ]
    return product(
        [
            member(
                inputs,
                "Replaced molecule",
                crystal,
                parents,
                {
                    "deleted_source_site_ids": [
                        s.site_id
                        for s in inputs.snapshot.sites
                        if s.molecule_index == host
                    ],
                    "replacement_mapping": transferred,
                    "target_ref": inputs.target_snapshot.ref.to_dict(),
                    "align_method": params.align_method,
                    "clash_threshold_A": params.clash_threshold,
                    "max_rotation_attempts": 0,
                    "clash_scope": "MCK direct host coordinates",
                },
            )
        ]
    )


SPECS = (
    spec(
        "surface_terminations",
        "Compare Miller surface terminations",
        "StructureSet",
        Surface,
        surfaces,
        required=(
            "molcrys_kit.operations.enumerate_terminations",
            "molcrys_kit.operations.generate_slabs_with_terminations",
        ),
    ),
    spec(
        "reorient_crystal",
        "Reorient the crystal cell",
        "Structure",
        Reorient,
        reorient,
        required=("molcrys_kit.operations.reorient_crystal",),
    ),
    spec(
        "transform_cell",
        "Transform the crystal cell",
        "Structure",
        Cell,
        transform_cell,
        required=("molcrys_kit.structures.MolecularCrystal",),
    ),
    spec(
        "generate_vacancy",
        "Create a molecular vacancy",
        "StructureSet",
        Vacancy,
        vacancy,
        required=("molcrys_kit.operations.generate_vacancy",),
    ),
    spec(
        "replace_molecule",
        "Replace a molecule from another revision",
        "Structure",
        Replacement,
        replacement,
        required=("molcrys_kit.operations.replace_molecule",),
        target=True,
    ),
)
