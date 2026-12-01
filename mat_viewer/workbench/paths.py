"""Mapped rigid, variable-cell and symmetry paths from public MCK operations."""

from __future__ import annotations

from dataclasses import replace
from functools import partial
from typing import Annotated

import numpy as np
from pydantic import Field

from ..effects.errors import OperationRejected
from .contracts import Capability, Product
from .path_records import (
    MAX_SITE_FRAMES,
    PathData,
    PathOptions,
    RigidOptions,
    endpoint_map,
    export_path,
)

MAX_SYMMETRY_MOLECULE_PAIRS = 4096


def molecule_pairs(inputs, order):
    """Project the declared global map into complete source/target molecules."""
    left, right = inputs.snapshot.sites, inputs.target_snapshot.sites
    by_molecule = {}
    for source in left:
        target = right[order[source.global_index]]
        by_molecule.setdefault(source.molecule_index, []).append((source, target))
    for idx, pairs in sorted(by_molecule.items()):
        pairs.sort(key=lambda pair: pair[0].local_index)
        partner = pairs[0][1].molecule_index
        if any(b.molecule_index != partner for _, b in pairs) or len(pairs) != len(
            inputs.target.molecules[partner]
        ):
            raise ValueError(
                "the site map must preserve each complete molecular component"
            )
        yield idx, partner, np.array([b.local_index for _, b in pairs], dtype=int)


def rigid_path(inputs, options, *, variable_cell=False):
    from molcrys_kit.operations import (
        MoleculeMatch,
        VCMoleculeMatch,
        interpolate_crystal,
        interpolate_crystal_vc,
    )
    from molcrys_kit.utils.geometry import (
        cart_to_frac,
        kabsch_align,
        rotation_to_axis_angle,
    )
    from molcrys_kit.utils.lattice_mic import minimum_image_cartesian

    order, policy = endpoint_map(inputs, options, variable_cell=variable_cell)
    matches, evidence = [], []
    for i, j, mapping in molecule_pairs(inputs, order):
        inputs.check_cancelled()
        a, b = inputs.crystal.molecules[i], inputs.target.molecules[j]
        com_a, com_b = a.get_center_of_mass(), b.get_center_of_mass()
        initial, final = a.positions - com_a, b.positions[mapping] - com_b
        rotation, rmsd = kabsch_align(initial, final)
        axis, angle = rotation_to_axis_angle(rotation)
        residual = float(np.max(np.linalg.norm(initial @ rotation.T - final, axis=1)))
        if residual > options.endpoint_tolerance_A:
            raise ValueError(
                f"molecule {i} is not proper-rigid reachable: maximum fit error {residual:.6g} Å"
            )
        common = dict(
            idx_a=i,
            idx_b=j,
            atom_mapping=mapping,
            rotation_matrix=rotation,
            axis=axis,
            angle_rad=angle,
            fit_rmsd=rmsd,
        )
        if variable_cell:
            matches.append(
                VCMoleculeMatch(
                    **common,
                    frac_com_a=cart_to_frac(com_a, inputs.crystal.lattice),
                    frac_com_b=cart_to_frac(com_b, inputs.target.lattice),
                )
            )
        else:
            delta = minimum_image_cartesian(
                com_b - com_a, inputs.crystal.lattice, inputs.crystal.pbc
            )
            matches.append(
                MoleculeMatch(
                    **common,
                    com_a=com_a,
                    com_b=com_b,
                    com_b_unwrapped=com_a + delta,
                    com_translation=delta,
                    pose_rmsd=rmsd,
                )
            )
        evidence.append(
            {
                "source_molecule": i,
                "target_molecule": j,
                "proper_fit_rmsd_A": rmsd,
                "rotation_matrix": rotation.tolist(),
                "angle_degrees": float(np.degrees(angle)),
            }
        )
    if variable_cell:
        method = "variable_cell_slerp"
        frames = interpolate_crystal_vc(
            inputs.crystal, inputs.target, n_images=options.n_images, matches=matches
        )
    else:
        method = options.method
        frames = interpolate_crystal(
            inputs.crystal,
            inputs.target,
            method=method,
            n_images=options.n_images,
            matches=matches,
        )
    diagnostics = {
        "cell_mode": "variable" if variable_cell else "fixed",
        "molecules": evidence,
    }
    return export_path(inputs, options, order, policy, method, frames, diagnostics)


IntRow = Annotated[list[int], Field(min_length=3, max_length=3)]


class SymmetryOptions(RigidOptions):
    rotation: Annotated[list[IntRow], Field(min_length=3, max_length=3)]
    translation: Annotated[list[float], Field(min_length=3, max_length=3)]


def symmetry_path(inputs, options):
    from molcrys_kit.operations import (
        SymmetryPathConfig,
        build_symmetry_path_plan,
        interpolate_symmetry_path,
    )
    from molcrys_kit.structures import FractionalAffineOperation

    from ..effects.snapshot import snapshot_from_crystal

    size = len(inputs.crystal.molecules)
    partners = len(inputs.target.molecules) if inputs.target is not None else size
    if (
        size * partners > MAX_SYMMETRY_MOLECULE_PAIRS
        or inputs.snapshot.n_sites * options.n_images > MAX_SITE_FRAMES
    ):
        raise ValueError(
            "requested symmetry path exceeds the molecular assignment or image budget"
        )
    operation = FractionalAffineOperation(
        options.rotation, options.translation, source="workbench request"
    )
    config = SymmetryPathConfig(
        method=options.method,
        n_images=options.n_images,
        correspondence_tolerance_angstrom=options.endpoint_tolerance_A,
        max_isomorphisms=256,
    )
    plan = build_symmetry_path_plan(
        inputs.crystal, operation, target=inputs.target, config=config
    )
    if inputs.target is None:
        inputs = replace(
            inputs,
            target=plan.target,
            target_snapshot=snapshot_from_crystal(plan.target, ref=inputs.snapshot.ref),
        )
    order, policy = endpoint_map(inputs, options)
    supplied = {
        i: (j, mapping.tolist()) for i, j, mapping in molecule_pairs(inputs, order)
    }
    actual = {
        m.source_molecule_index: (
            m.target_molecule_index,
            m.atom_correspondence.source_to_target.tolist(),
        )
        for m in plan.provenance.correspondence.molecule_matches
    }
    if actual != supplied:
        raise ValueError(
            "MolCrysKit's symmetry correspondence differs from the requested atom map"
        )
    return export_path(
        inputs,
        options,
        order,
        policy,
        options.method,
        interpolate_symmetry_path(plan),
        {"cell_mode": "fixed", "symmetry": plan.provenance.to_dict()},
    )


def _run(adapter, inputs, options):
    """Known scientific refusals are returned with their cause and zero frames."""
    try:
        return adapter(inputs, options)
    except OperationRejected:
        raise
    except (ValueError, np.linalg.LinAlgError) as exc:
        return Product(
            {"reason": str(exc), "error_type": type(exc).__name__, "frames": []},
            status="rejected",
        )


def path_capability(name, title, parameters, adapter, *requires, target_required=True):
    return Capability(
        name,
        title,
        "Path",
        parameters,
        partial(_run, adapter),
        requires=(
            "molcrys_kit.analysis.check_hard_clash",
            "molcrys_kit.io.write_extxyz",
            "molcrys_kit.operations.SignedVolumeCoordinate",
            *("molcrys_kit.operations." + r for r in requires),
        ),
        target_required=target_required,
        data_model=PathData,
    )


def specs():
    from .path_internal import ConformerOptions, conformer_path
    from .path_reactive import ReactiveOptions, reactive_path

    return (
        path_capability(
            "interpolate_crystal",
            "Rigid crystal path",
            RigidOptions,
            rigid_path,
            "interpolate_crystal",
            "MoleculeMatch",
        ),
        path_capability(
            "interpolate_crystal_vc",
            "Variable-cell crystal path",
            PathOptions,
            partial(rigid_path, variable_cell=True),
            "interpolate_crystal_vc",
            "VCMoleculeMatch",
        ),
        path_capability(
            "interpolate_conformer",
            "Molecular internal-coordinate path",
            ConformerOptions,
            conformer_path,
            "interpolate_molecule_with_internal_dofs",
            "partition_at_bond",
        ),
        path_capability(
            "symmetry_path",
            "Symmetry-related crystal path",
            SymmetryOptions,
            symmetry_path,
            "build_symmetry_path_plan",
            "interpolate_symmetry_path",
        ),
        path_capability(
            "reactive_path",
            "Atom-mapped reactive path",
            ReactiveOptions,
            reactive_path,
            "interpolate_reactive_path",
            "write_reactive_path",
        ),
        path_capability(
            "generate_symmetry_path",
            "Generate a symmetry endpoint and path",
            SymmetryOptions,
            symmetry_path,
            "build_symmetry_path_plan",
            "interpolate_symmetry_path",
            target_required=False,
        ),
    )
