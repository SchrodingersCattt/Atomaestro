"""Read-only chemistry and validation adapters for a scientific revision.

Chemistry records and ring membership use the same MolCrysKit bridge as the
terminal inspector. Validation keeps upstream pass, failure and skip evidence.
"""

from __future__ import annotations

from dataclasses import asdict, replace
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..structure.chemistry_records import CrystalChemistryRecords
from .contracts import Capability, Inputs, Parameters, Product
from .scientific_contacts import INTERACTIONS
from .scientific_network import POLYHEDRON_NETWORK


class ChemistrySelection(Parameters):
    site_ids: list[str] = Field(
        default_factory=list,
        description="Source site IDs. Empty selects the full crystal.",
    )


class ChemistryReport(BaseModel):
    sites: list[dict[str, Any]]
    bonds: list[dict[str, Any]]
    rings: list[dict[str, Any]]
    chemistry: CrystalChemistryRecords


class MissingChemistry(ChemistryReport):
    chemistry: None


def chemistry(inputs: Inputs, params: ChemistrySelection) -> Product:
    from ..structure.molcrys_bridge import analyze_crystal

    snap = inputs.snapshot
    selected = set(params.site_ids)
    unknown = selected.difference(s.site_id for s in snap.sites)
    if unknown:
        raise ValueError(f"unknown source site IDs: {sorted(unknown)}")
    bridge = analyze_crystal(inputs.crystal, include_chemistry=True)
    by_global = {site.global_index: site.site_id for site in snap.sites}
    rings = []
    for ring in bridge.ring_records:
        ids = [by_global[i] for i in ring["cycle_atom_indices"]]
        if not selected or selected.intersection(ids):
            rings.append({**ring, "cycle_site_ids": ids})
    source = bridge.chemistry
    if source is not None and selected:
        selected_atoms = tuple(
            atom for atom in source.atoms if by_global[atom.source_index] in selected
        )
        atom_ids = {atom.atom_id for atom in selected_atoms}
        entities = {atom.entity_id for atom in selected_atoms}
        source = replace(
            source,
            atoms=selected_atoms,
            bonds=tuple(b for b in source.bonds if {b.atom1_id, b.atom2_id} & atom_ids),
            entities=tuple(e for e in source.entities if e.entity_id in entities),
        )
    result = {
        "sites": [
            s.to_dict() for s in snap.sites if not selected or s.site_id in selected
        ],
        "bonds": [
            b.to_dict()
            for b in snap.bonds
            if not selected or {b.left_site_id, b.right_site_id} & selected
        ],
        "rings": rings,
        "chemistry": None if source is None else asdict(source),
    }
    if source is None:
        return Product(
            result,
            warnings=["MolCrysKit supplied no chemical identity report."],
            status="indeterminate",
        )
    return Product(result, warnings=list(source.warnings))


class ValidationOptions(Parameters):
    profile: Literal["complete-crystal", "fragment"] | None = Field(
        default=None, description="Omit to use the MolCrysKit structure-scope profile."
    )
    reference_formula: str | None = None
    hard_clash_scale: float | None = Field(default=None, gt=0)
    hard_clash_tolerance: float | None = Field(default=None, ge=0)
    intermolecular_clash_scale: float | None = Field(default=None, gt=0)
    intermolecular_clash_tolerance: float | None = Field(default=None, ge=0)
    bond_distance_min_factor: float | None = Field(default=None, gt=0)
    bond_distance_max_factor: float | None = Field(default=None, gt=0)
    max_clashes: int | None = Field(default=None, ge=0)
    ignore_hh: bool | None = None


class ValidationCheck(BaseModel):
    name: str
    status: Literal["passed", "failed", "skipped", "indeterminate"]
    upstream_status: str
    message: str
    details: dict[str, Any]
    site_ids: list[str]
    pairs: list[dict[str, Any]]


class ValidationReport(BaseModel):
    passed: bool | None
    status: Literal["passed", "failed", "indeterminate"]
    checks: list[ValidationCheck]
    cell_integrity: dict[str, Any]
    validated_input: Literal["source", "target"]


def validation_check(item, sites) -> dict:
    details = item.details
    indices = set(details.get("isolated_indices", ()))
    pairs = []
    for i, j, distance in details.get("pairs", ()):
        indices.update((i, j))
        pairs.append(
            {"site_ids": [sites[i], sites[j]], "distance_A": distance, "image": None}
        )
    for row in details.get("out_of_range", ()):
        indices.update(row["pair"])
        pairs.append(
            {
                "site_ids": [sites[i] for i in row["pair"]],
                "distance_A": row["distance"],
                "image": None,
            }
        )
    # MCK 0.9.x exposes a compatibility pass for formula checks that could
    # not run. Keep its status alongside the explicit lack of evidence.
    status = item.status
    if item.name == "formula_consistency":
        status = {"no_reference": "skipped", "parse_error": "indeterminate"}.get(
            details.get("mismatch_reason"), status
        )
    return {
        "name": item.name,
        "status": status,
        "upstream_status": item.status,
        "message": item.message,
        "details": details,
        "site_ids": [sites[i] for i in sorted(indices)],
        "pairs": pairs,
    }


HOME_CELL_CHECK = "molecule_centroids_in_cell"


def validate(inputs: Inputs, params: ValidationOptions) -> Product:
    from molcrys_kit.analysis.cell_integrity import check_cell_integrity
    from molcrys_kit.analysis.sanity_check import (
        check_topology_preservation,
        sanity_check,
    )

    paired = inputs.target is not None
    evaluated = inputs.target if paired else inputs.crystal
    snap = inputs.target_snapshot if paired else inputs.snapshot
    if not snap.sites:
        return Product(
            {"reason": "No sites are available for validation."}, status="indeterminate"
        )
    by_index = {site.global_index: site.site_id for site in snap.sites}
    run = sanity_check(evaluated, **params.model_dump(exclude_none=True))
    cell = check_cell_integrity(evaluated, reference=inputs.crystal if paired else None)
    checks = [validation_check(item, by_index) for item in run.results]
    if paired:
        checks.append(
            validation_check(
                check_topology_preservation(inputs.crystal, evaluated), by_index
            )
        )
    statuses = {item["status"] for item in checks}
    # A source molecule drawn just outside the home cell is the same crystal as
    # its image inside. Only a transformed target promises a wrapped image.
    warnings = []
    decisive = dict(cell.checks)
    if not paired and not decisive.pop(HOME_CELL_CHECK, True):
        warnings.append(
            "Some molecule centroids lie outside the home cell. This is a choice of "
            "periodic image, so it does not fail validation."
        )
    status = (
        "failed"
        if not all(decisive.values()) or "failed" in statuses
        else ("indeterminate" if "indeterminate" in statuses else "passed")
    )
    return Product(
        {
            "passed": None if status == "indeterminate" else status == "passed",
            "status": status,
            "checks": checks,
            "cell_integrity": cell.to_dict(),
            "validated_input": "target" if paired else "source",
        },
        warnings=warnings,
    )


_VALIDATION_DEPS = (
    "molcrys_kit.analysis.sanity_check.sanity_check",
    "molcrys_kit.analysis.cell_integrity.check_cell_integrity",
)
SPECS = (
    Capability(
        "chemistry",
        "Chemical identity and evidence",
        "AnalysisReport",
        ChemistrySelection,
        chemistry,
        requires=("molcrys_kit.infer_chemistry", "molcrys_kit.assign_stereochemistry"),
        data_model=ChemistryReport, indeterminate_model=MissingChemistry,
    ),
    Capability(
        "validate",
        "Validate a structure",
        "AnalysisReport",
        ValidationOptions,
        validate,
        requires=_VALIDATION_DEPS,
        data_model=ValidationReport,
    ),
    Capability(
        "validate_against",
        "Validate target against source",
        "AnalysisReport",
        ValidationOptions,
        validate,
        requires=(
            *_VALIDATION_DEPS,
            "molcrys_kit.analysis.sanity_check.check_topology_preservation",
        ),
        target_required=True,
        data_model=ValidationReport,
    ),
    INTERACTIONS,
    POLYHEDRON_NETWORK,
)
