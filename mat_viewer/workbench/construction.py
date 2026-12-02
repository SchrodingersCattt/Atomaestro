"""Candidate structures, MCK integrity reports, and lineage for scientific construction."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import Any

import numpy as np

from ..effects.errors import ValidationError
from ..operations.scientific_warnings import capture_scientific_warnings
from .contracts import Capability, Parameters, Product, structure_outcome


# Interactive requests are stored in one portable archive. Bound work before
# MCK expands a shape, a plane or a replica set.
MAX_SOURCE_SITES = 2_000
MAX_PRODUCT_SITES = 50_000
MAX_SHAPE_UNITS = 1_000_000
MAX_TERMINATIONS = 32


class Integrity(Parameters):
    passed: bool
    checks: dict[str, bool]
    details: dict[str, Any]


class Member(Parameters):
    label: str
    site_count: int
    molecule_count: int
    integrity: Integrity
    evidence: dict[str, Any]


class Refusal(Parameters):
    type: str
    message: str
    max_atoms: int | None = None
    actual_atom_count: int | None = None
    cuttable_bonds: list[list[str]] | None = None


class ConstructionReport(Parameters):
    members: list[Member]
    refusal: Refusal | None = None


def member(
    inputs,
    label,
    crystal,
    source_ids,
    evidence,
    *,
    compare_input=False,
    whole_molecules=False,
    image_shifts=None,
):
    from molcrys_kit.analysis import check_cell_integrity

    if len(source_ids) > MAX_PRODUCT_SITES:
        raise ValidationError(f"construction exceeds {MAX_PRODUCT_SITES} output sites")
    if whole_molecules:
        from collections import defaultdict

        parents, children = defaultdict(list), defaultdict(list)
        for atom in inputs.snapshot.sites:
            parents[atom.molecule_index].append(atom.site_id)
        for atom, origin in zip(crystal.get_site_records(), source_ids):
            children[atom.molecule_index].append(origin)
        units = {tuple(sorted(value)) for value in parents.values()}
        if any(tuple(sorted(value)) not in units for value in children.values()):
            raise ValidationError("one or more generated molecules lost source members")
        evidence = {**evidence, "complete_source_molecules": True}
    outcome = structure_outcome(
        crystal,
        inputs.snapshot,
        source_ids=source_ids,
        image_shifts=image_shifts,
        provenance={"construction": evidence},
    )
    integrity = check_cell_integrity(
        crystal, inputs.crystal if compare_input else None
    ).to_dict()
    report = {
        "label": label,
        "site_count": len(source_ids),
        "molecule_count": len(crystal.molecules),
        "integrity": integrity,
        "evidence": evidence,
    }
    return (label, outcome), report


def product(members, *, files=None):
    outputs, reports = zip(*members)
    return Product(
        {"members": list(reports)},
        list(outputs),
        files=files or {},
        status="constructed",
    )


def site(snapshot, site_id):
    try:
        return snapshot.site(site_id)
    except KeyError as exc:
        raise ValidationError(f"unknown source site ID {site_id!r}") from exc


def tagged_copy(crystal):
    """Carry parent IDs through upstream copy/replication with a transient ASE array.

    MCK assigns unique atom IDs when it replicates a molecule. This additional
    array travels with each copied atom so no lineage ever uses its coordinates
    or depends on the spelling of the new IDs.
    """
    from molcrys_kit.constants.config import KEY_ATOM_ID

    source = crystal.copy()
    key = "_atomaestro_parent_site"
    while any(key in mol.arrays for mol in source.molecules):
        key += "_"
    for mol in source.molecules:
        mol.set_array(key, np.asarray(mol.arrays[KEY_ATOM_ID], dtype=str))
    return source, key


def consume_lineage(crystal, key):
    mapped = [
        str(crystal.molecules[r.molecule_index].arrays[key][r.local_index])
        for r in crystal.get_site_records()
    ]
    for mol in crystal.molecules:
        mol.set_array(key, None)
    return mapped


def preserved_ids(crystal):
    return [str(record.site_id) for record in crystal.get_site_records()]


def require_molecular(inputs):
    report = inputs.crystal.get_connectivity_report()
    if report.max_rank:
        raise ValidationError(
            f"complete finite molecules are required; MCK reports translation rank {report.max_rank}"
        )


def require_periodic(inputs):
    if not all(inputs.snapshot.pbc):
        raise ValidationError(
            "this construction requires a three-dimensional periodic source"
        )


def _run(function, inputs, params):
    from molcrys_kit.operations import LigandTopologyOverflowError, MoleculeClashError

    caught = []
    try:
        if inputs.snapshot.n_sites > MAX_SOURCE_SITES or (
            inputs.target_snapshot and inputs.target_snapshot.n_sites > MAX_SOURCE_SITES
        ):
            raise ValidationError(
                f"interactive construction accepts at most {MAX_SOURCE_SITES} input sites"
            )
        with capture_scientific_warnings() as caught:
            result = function(inputs, params)
    except (ValueError, MoleculeClashError) as exc:
        refusal = {"type": type(exc).__name__, "message": str(exc)}
        if isinstance(exc, LigandTopologyOverflowError):
            ids = {s.global_index: s.site_id for s in inputs.snapshot.sites}
            refusal.update(
                max_atoms=exc.max_atoms,
                actual_atom_count=exc.actual_atom_count,
                cuttable_bonds=[[ids[a], ids[b]] for a, b in exc.candidates],
            )
        return Product(
            {"members": [], "refusal": refusal}, warnings=caught, status="rejected"
        )
    result.warnings.extend(caught)
    return result


def spec(
    name: str,
    title: str,
    kind,
    params,
    function: Callable,
    *,
    required: tuple[str, ...],
    target=False,
):
    return Capability(
        name,
        title,
        kind,
        params,
        partial(_run, function),
        requires=(*required, "molcrys_kit.analysis.check_cell_integrity"),
        target_required=target,
        data_model=ConstructionReport,
    )


def construction_specs():
    from .carving import SPECS as carving
    from .crystal_builders import SPECS as builders
    from .replica_assembly import SPECS as replicas

    return (*carving, *builders, *replicas)
