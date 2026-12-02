"""Generate and place explicitly named disorder realizations in a supercell."""

from __future__ import annotations

import math
from typing import Annotated, Literal

from pydantic import Field, model_validator

from ..effects.errors import ValidationError
from ..effects.native_io import read_structure_member
from ..operations.disorder import MAX_CANDIDATES_PER_SET, MAX_DISORDER_SEED
from ..operations.disorder_ensemble import Realization, disorder_request, generate_realizations
from .construction import MAX_PRODUCT_SITES, Member, member, product, require_periodic, spec
from .contracts import Capability, Parameters, Product
from .structural_edits import Positive


class Generation(Parameters):
    method: Literal["optimal", "enumerate", "random"] = "enumerate"
    count: int = Field(default=5, ge=1, le=MAX_CANDIDATES_PER_SET)
    seed: int | None = Field(default=None, ge=0, le=MAX_DISORDER_SEED)
    coupled: bool = False
    independent_assemblies: bool = False


class Assembly(Generation):
    scaling: Annotated[list[Positive], Field(min_length=3, max_length=3)]
    realization_ids: Annotated[
        list[str], Field(min_length=1, max_length=MAX_PRODUCT_SITES)
    ] = Field(description="One selected realization ID per cell. c varies fastest, then b, then a.")
    ensemble_artifact_id: str | None = Field(
        default=None,
        description=(
            "Replay realizations from this constructed disorder_candidates archive. "
            "Leave empty to generate the ensemble again."
        ),
    )

    @model_validator(mode="after")
    def validate_design(self):
        if self.method == "random" and self.seed is None:
            raise ValueError("supply the seed from the candidate generation")
        if len(self.realization_ids) != math.prod(self.scaling):
            raise ValueError("supply exactly one realization ID per supercell position")
        return self


class EnsembleReport(Parameters):
    members: list[Member]
    method: str
    requested_count: int
    actual_count: int
    unique_count: int
    effective_seed: int | None


def ensemble(inputs, params):
    require_periodic(inputs)
    request = disorder_request(**params.model_dump())
    if inputs.snapshot.n_sites * request["count"] > MAX_PRODUCT_SITES:
        raise ValidationError("requested disorder structure set exceeds the interactive site budget")
    replicas, warnings = generate_realizations(inputs.crystal, inputs.snapshot, request)
    outputs, reports, unique_ids = [], [], set()
    for index, replica in enumerate(replicas):
        known = replica.realization_id in unique_ids
        unique_ids.add(replica.realization_id)
        output, report = member(inputs, f"{request['method'].capitalize()} {index + 1}", replica.crystal,
                                replica.kept_site_ids, {**request, "realization_id": replica.realization_id,
                                "kept_site_ids": replica.kept_site_ids, "kept_indices": replica.kept_indices,
                                "duplicate": known})
        outputs.append(output)
        reports.append(report)
    return Product({"members": reports, "method": request["method"], "requested_count": request["count"],
                    "actual_count": len(replicas), "unique_count": len(unique_ids), "effective_seed": request["seed"]},
                   structures=outputs, warnings=list(warnings), status="constructed" if replicas else "indeterminate")


def frozen_realizations(inputs, params):
    """Load the archived ensemble instead of asking MolCrysKit to generate it again."""

    if inputs.artifacts is None or not params.ensemble_artifact_id:
        raise ValidationError("a frozen ensemble requires the workbench artifact store")
    manifest = inputs.artifacts.read(params.ensemble_artifact_id)
    if manifest.get("capability") != "disorder_candidates" or manifest.get("status") != "constructed":
        raise ValidationError("ensemble_artifact_id must name a constructed disorder_candidates archive")
    recorded = manifest.get("inputs") or []
    if not recorded or recorded[0].get("fingerprint") != inputs.snapshot.fingerprint:
        raise ValidationError("frozen ensemble does not match this source fingerprint")
    stored = manifest.get("parameters") or {}
    for key in ("method", "count", "seed", "coupled", "independent_assemblies"):
        if stored.get(key) != getattr(params, key):
            raise ValidationError("frozen ensemble recipe does not match this assembly")
    reports = list((manifest.get("data") or {}).get("members") or [])
    structures = list(manifest.get("structures") or [])
    if not structures or len(structures) != len(reports):
        raise ValidationError("frozen ensemble archive has no ordered realizations")
    rows = []
    for item, report in zip(structures, reports):
        crystal, record = read_structure_member(inputs.artifacts.member(manifest, item["member"]))
        evidence = dict((record.get("provenance") or {}).get("construction") or {})
        identity = evidence.get("realization_id")
        reported = (report.get("evidence") or {}).get("realization_id")
        if not identity or identity != reported:
            raise ValidationError("frozen ensemble member has no stable realization id")
        rows.append(Realization(
            crystal,
            [int(i) for i in evidence.get("kept_indices") or []],
            [str(site_id) for site_id in evidence.get("kept_site_ids") or []],
            str(identity),
        ))
    return rows, list(manifest.get("warnings") or [])


def assemble(inputs, params):
    from molcrys_kit.operations import assemble_replica_supercell

    require_periodic(inputs)
    if inputs.snapshot.n_sites * len(params.realization_ids) > MAX_PRODUCT_SITES:
        raise ValidationError("replica assembly exceeds the interactive site budget")
    request = disorder_request(
        params.method,
        params.count,
        params.seed,
        params.coupled,
        params.independent_assemblies,
    )
    if params.ensemble_artifact_id:
        realizations, warnings = frozen_realizations(inputs, params)
    else:
        realizations, warnings = generate_realizations(
            inputs.crystal, inputs.snapshot, request
        )
    by_id = {}
    for i, realization in enumerate(realizations):
        by_id.setdefault(realization.realization_id, i)
    if any(id_ not in by_id for id_ in params.realization_ids):
        raise ValidationError(
            "a chosen realization is absent from this source and generation recipe"
        )
    indices = [by_id[x] for x in params.realization_ids]
    crystals = [r.crystal for r in realizations]
    result = assemble_replica_supercell(crystals, tuple(params.scaling), indices)
    # The builder carries each output molecule's source replica, molecule and
    # integer cell translation. It can rename repeated atom IDs in the product.
    original = [
        {
            (s.molecule_index, s.local_index): s.site_id
            for s in crystal.get_site_records()
        }
        for crystal in crystals
    ]
    ids, images = [], []
    for record in result.get_site_records():
        info = result.molecules[record.molecule_index].info
        replica = info["source_replica_index"]
        ids.append(
            original[replica][(info["source_molecule_index"], record.local_index)]
        )
        images.append(list(info["unit_cell_translation"]))
    evidence = {
        **request,
        "scaling": params.scaling,
        "realization_ids": params.realization_ids,
        **result.metadata["replica_supercell"],
    }
    candidate, report = member(
        inputs, "Ordered replica supercell", result, ids, evidence
    )
    for mapping, image in zip(candidate[1].mappings, images):
        mapping["image"] = image
    output = product([(candidate, report)])
    output.warnings.extend(warnings)
    return output


SPECS = (
    Capability(
        "disorder_candidates", "Explore ordered disorder candidates", "StructureSet", Generation, ensemble,
        requires=("molcrys_kit.analysis.disorder.generate_ordered_replicas_from_disordered_sites",
                  "molcrys_kit.analysis.check_cell_integrity"),
        data_model=EnsembleReport,
    ),
    spec(
        "assemble_replica_supercell",
        "Assemble chosen disorder realizations",
        "Structure",
        Assembly,
        assemble,
        required=("molcrys_kit.operations.assemble_replica_supercell",),
    ),
)
