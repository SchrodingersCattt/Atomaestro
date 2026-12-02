"""Molecule-level polyhedron networks, projected without merging disorder realizations."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from ..effects.crystal_codec import content_digest as digest, encode_json as encoded
from .contracts import Capability, Inputs, Parameters, Product
from .scientific_contacts import (
    Image,
    Point,
    Positive,
    Segment,
    molecule_indices,
    search_budget,
)


class NetworkOptions(Parameters):
    central: str = Field(
        min_length=1, description="MolCrysKit central moiety, e.g. Na."
    )
    ligand: str = Field(min_length=1, description="MolCrysKit ligand moiety, e.g. Cl.")
    central_site_ids: list[str] = Field(
        default_factory=list, description="Source sites selecting center molecules."
    )
    ligand_site_ids: list[str] = Field(
        default_factory=list, description="Source sites selecting ligand molecules."
    )
    central_species: str | None = None
    ligand_species: str | None = None
    center_kind: Literal["centroid", "com", "heavy_centroid"] = "centroid"
    cutoff: Positive | None = None
    hard_cutoff: Positive | None = None
    enforce_enclosure: bool = True
    fallback_max: int | None = Field(default=None, gt=0)
    disorder_policy: Literal["major", "exclusive", "as_refined"] = "major"
    classify_boundary: bool = True
    include_cycle_translations: bool = False


class NetworkSegment(Segment):
    network_index: int
    image: Image


class NetworkContact(BaseModel):
    id: str
    kind: str
    network_index: int
    left: dict[str, int]
    right: dict[str, int]
    right_image_shift: Image
    relation: str
    ambiguity: str | None
    shared_vertices: list[dict[str, Any]]


class Shell(BaseModel):
    model_config = ConfigDict(extra="allow")
    molecule_index: int
    realization_index: int
    formula: str
    species_id: str
    center_position_A: Point
    vertices: list[dict[str, Any]]
    criterion: str
    rejection_reason: str | None


class Component(BaseModel):
    model_config = ConfigDict(extra="allow")
    centres: list[dict[str, int]]
    rank: int
    translation_generators: list[Image]


class ConditionedNetwork(BaseModel):
    model_config = ConfigDict(extra="allow")
    shells: list[Shell]
    contacts: list[dict[str, Any]]
    components: list[Component]
    lattice_A: list[Point]
    pbc: list[bool]
    boundary: dict[str, Any] | None


class NetworkReport(BaseModel):
    networks: list[ConditionedNetwork]
    configuration_status: str
    centre_disorder: str
    ligand_disorder: str
    warnings: list[str]
    source_molecule_sites: dict[str, list[str]]
    contacts: list[NetworkContact]
    segments: list[NetworkSegment]


def polyhedron_network(inputs: Inputs, params: NetworkOptions) -> Product:
    from molcrys_kit.analysis import molecular_polyhedron_network
    from molcrys_kit.analysis.packing_shell import DEFAULT_MOLECULAR_SEARCH_CUTOFF

    kwargs = params.model_dump(
        exclude={"central_site_ids", "ligand_site_ids"}, exclude_none=True
    )
    for option, ids in (
        ("central_indices", params.central_site_ids),
        ("ligand_indices", params.ligand_site_ids),
    ):
        if ids:
            kwargs[option] = sorted(molecule_indices(inputs.snapshot, ids))
    refusal = search_budget(
        inputs,
        max(
            params.cutoff or DEFAULT_MOLECULAR_SEARCH_CUTOFF, params.hard_cutoff or 0.0
        ),
    )
    if refusal:
        return refusal
    try:
        report = molecular_polyhedron_network(inputs.crystal, **kwargs)
    except ValueError as exc:
        return Product({"reason": str(exc)}, status="rejected")
    contacts, segments = [], []
    for index, network in enumerate(report.networks):
        positions = {
            shell.centre: np.asarray(shell.center_position_A)
            for shell in network.shells
        }
        for item in network.contacts:
            row = item.to_dict()
            identity = [index, row["left"], row["right"], row["right_image_shift"]]
            contact_id = f"network-{digest(encoded(identity))}"
            contacts.append(
                {**row, "id": contact_id, "kind": item.relation, "network_index": index}
            )
            end = (
                positions[item.right]
                + np.asarray(item.right_image_shift) @ network.lattice_A
            )
            segments.append(
                {
                    "id": contact_id,
                    "kind": item.relation,
                    "network_index": index,
                    "start_A": positions[item.left].tolist(),
                    "end_A": end.tolist(),
                    "image": row["right_image_shift"],
                }
            )
    source_sites = defaultdict(list)
    for site in inputs.snapshot.sites:
        source_sites[str(site.molecule_index)].append(site.site_id)
    return Product(
        {
            **report.to_dict(),
            "source_molecule_sites": dict(source_sites),
            "contacts": contacts,
            "segments": segments,
        },
        warnings=list(report.warnings),
    )


POLYHEDRON_NETWORK = Capability(
    "polyhedron_network",
    "Periodic polyhedron network",
    "AnalysisReport",
    NetworkOptions,
    polyhedron_network,
    requires=("molcrys_kit.analysis.molecular_polyhedron_network",),
    data_model=NetworkReport,
)
