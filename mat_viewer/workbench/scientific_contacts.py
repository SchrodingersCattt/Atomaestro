"""Project MolCrysKit interaction participants into source-linked overlay segments."""

from __future__ import annotations

from dataclasses import asdict
from math import ceil, isfinite, prod
from typing import Annotated, Any, Literal

import numpy as np
from pydantic import BaseModel, Field

from ..effects.crystal_codec import content_digest as digest, encode_json as encoded
from .contracts import Capability, Inputs, Parameters, Product


Positive = Annotated[float, Field(gt=0)]
Angle = Annotated[float, Field(ge=0, le=180)]
Image = Annotated[list[int], Field(min_length=3, max_length=3)]
Point = Annotated[list[float], Field(min_length=3, max_length=3)]
MAX_PAIR_IMAGES = 2_000_000


class HydrogenCriteria(Parameters):
    max_h_acceptor_distance_A: Positive | None = None
    min_dha_angle_deg: Angle | None = None


class HalogenCriteria(Parameters):
    max_x_acceptor_distance_A: Positive | None = None
    min_dxa_angle_deg: Angle | None = None


class PiCriteria(Parameters):
    max_centroid_distance_A: Positive | None = None
    max_t_shape_centroid_distance_A: Positive | None = None
    max_interplane_distance_A: Positive | None = None
    max_parallel_normal_angle_deg: Angle | None = None
    min_t_shape_normal_angle_deg: Angle | None = None
    aromatic_only: bool | None = None


class InteractionOptions(Parameters):
    hydrogen_bond: HydrogenCriteria = Field(default_factory=HydrogenCriteria)
    halogen_bond: HalogenCriteria = Field(default_factory=HalogenCriteria)
    pi_stacking: PiCriteria = Field(default_factory=PiCriteria)
    molecule_site_ids: list[str] = Field(
        default_factory=list,
        description="Identify molecules by one or more source sites.",
    )
    image: Image | None = Field(
        default=None, description="Optional lattice image of a selected participant."
    )


class Segment(BaseModel):
    id: str
    kind: str
    subtype: str | None = None
    start_A: Point
    end_A: Point


class Participant(BaseModel):
    molecule_index: int
    site_ids: list[str]
    image: Image
    position_A: Point
    source: dict[str, Any]


class Contact(BaseModel):
    id: str
    kind: Literal["hydrogen_bond", "halogen_bond", "pi_stacking"]
    subtype: str | None
    participants: dict[str, Participant]
    image: Image
    metrics: dict[str, float | None]
    score: float | None
    evidence: dict[str, Any]


class InteractionReport(BaseModel):
    criteria: dict[str, Any]
    source_profile: dict[str, Any]
    contacts: list[Contact]
    segments: list[Segment]


def molecule_indices(snapshot, site_ids):
    by_id = {s.site_id: s.molecule_index for s in snapshot.sites}
    unknown = set(site_ids).difference(by_id)
    if unknown:
        raise ValueError(f"unknown source site IDs: {sorted(unknown)}")
    return {by_id[site_id] for site_id in site_ids}


def search_budget(inputs, radius):
    """Bound the molecule × molecule × image search before MCK allocates its tables."""
    periodic = np.asarray(inputs.snapshot.pbc)
    images = 1
    if periodic.any():
        reciprocal = np.linalg.inv(np.asarray(inputs.snapshot.lattice))[:, periodic]
        spans = np.linalg.norm(reciprocal, axis=0)
        if not isfinite(radius) or any(
            radius > MAX_PAIR_IMAGES / span for span in spans
        ):
            return Product(
                {
                    "reason": "Periodic search exceeds the workbench pair-image limit",
                    "max_pair_images": MAX_PAIR_IMAGES,
                },
                status="rejected",
            )
        images = prod(2 * ceil(radius * span) + 3 for span in spans)
    estimate = len(inputs.crystal.molecules) ** 2 * images
    if estimate > MAX_PAIR_IMAGES:
        return Product(
            {
                "reason": "Periodic search exceeds the workbench pair-image limit",
                "max_pair_images": MAX_PAIR_IMAGES,
                "estimated_pair_images": estimate,
            },
            status="rejected",
        )
    return None


def _participant(ref, sites, lattice):
    # RingRef provides its participating local atom indices; AtomRef has a
    # single one. Both are relative to an unwrapped source molecule and image.
    local_indices = (
        ref.atom_indices if hasattr(ref, "atom_indices") else (ref.atom_index,)
    )
    members = [sites[(ref.molecule_index, i)] for i in local_indices]
    center = (
        np.mean([s.cartesian for s in members], axis=0)
        + np.asarray(ref.image) @ lattice
    )
    return {
        "molecule_index": ref.molecule_index,
        "site_ids": [s.site_id for s in members],
        "image": list(ref.image),
        "position_A": center.tolist(),
        "source": ref.to_dict(),
    }


_ENDPOINTS = {
    "hydrogen_bond": ("hydrogen", "acceptor"),
    "halogen_bond": ("halogen", "acceptor"),
    "pi_stacking": ("ring1", "ring2"),
}


def interactions(inputs: Inputs, params: InteractionOptions) -> Product:
    from molcrys_kit.analysis.interactions import (
        HalogenBondCriteria,
        HydrogenBondCriteria,
        PiStackingCriteria,
        interaction_profile,
        scaled_cutoff,
    )

    selected = molecule_indices(inputs.snapshot, params.molecule_site_ids)
    criteria = {
        "hydrogen_bond": HydrogenBondCriteria(
            **params.hydrogen_bond.model_dump(exclude_none=True)
        ),
        "halogen_bond": HalogenBondCriteria(
            **params.halogen_bond.model_dump(exclude_none=True)
        ),
        "pi_stacking": PiStackingCriteria(
            **params.pi_stacking.model_dump(exclude_none=True)
        ),
    }
    radii = {
        "hydrogen_bond": criteria["hydrogen_bond"].max_h_acceptor_distance_A,
        "halogen_bond": criteria["halogen_bond"].max_x_acceptor_distance_A,
        "pi_stacking": max(
            criteria["pi_stacking"].max_t_shape_centroid_distance_A,
            criteria["pi_stacking"].max_centroid_distance_A,
        ),
    }
    refusal = search_budget(
        inputs,
        max(
            scaled_cutoff(r, criteria[kind].scoring_params) for kind, r in radii.items()
        ),
    )
    if refusal:
        return refusal
    profile = interaction_profile(
        inputs.crystal, **{f"{kind}_criteria": c for kind, c in criteria.items()}
    )
    sites = {(s.molecule_index, s.local_index): s for s in inputs.snapshot.sites}
    contacts, segments = [], []
    for item in profile.interactions:
        if not any(
            (not selected or ref.molecule_index in selected)
            and (params.image is None or list(ref.image) == params.image)
            for ref in item.participants.values()
        ):
            continue
        roles = {
            name: _participant(ref, sites, inputs.snapshot.lattice)
            for name, ref in item.participants.items()
        }
        keys = {name: [row["site_ids"], row["image"]] for name, row in roles.items()}
        contact_id = f"{item.kind}-{digest(encoded(keys))}"
        endpoints = _ENDPOINTS[item.kind]
        segments.append(
            {
                "id": contact_id,
                "kind": item.kind,
                "subtype": getattr(item, "subtype", None),
                "start_A": roles[endpoints[0]]["position_A"],
                "end_A": roles[endpoints[1]]["position_A"],
            }
        )
        metrics = {"distance_A": item.distance_A, "angle_deg": item.angle_deg}
        for name in (
            "donor_acceptor_distance_A",
            "lateral_offset_A",
            "plane_angle_deg",
            "approach_distance_A",
        ):
            if hasattr(item, name):
                metrics[name] = getattr(item, name)
        contacts.append(
            {
                "id": contact_id,
                "kind": item.kind,
                "subtype": getattr(item, "subtype", None),
                "participants": roles,
                "image": list(item.image),
                "metrics": metrics,
                "score": item.score,
                "evidence": item.metadata,
            }
        )
    warnings = []
    if not inputs.snapshot.species_counts.get("H"):
        warnings.append("No hydrogen sites are present for hydrogen-bond detection.")
    if any(s.occupancy < 1 or s.disorder_group for s in inputs.snapshot.sites):
        warnings.append(
            "The input has partial occupancy or disorder groups. Contacts describe this as-refined revision."
        )
    return Product(
        {
            "criteria": {name: asdict(row) for name, row in criteria.items()},
            "source_profile": profile.to_dict(),
            "contacts": contacts,
            "segments": segments,
        },
        warnings=warnings,
    )


INTERACTIONS = Capability(
    "interactions",
    "Intermolecular interactions",
    "AnalysisReport",
    InteractionOptions,
    interactions,
    requires=("molcrys_kit.analysis.interactions.interaction_profile",),
    data_model=InteractionReport,
)
