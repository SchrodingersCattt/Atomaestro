"""Transport MCK path geometry, its verified endpoint map and ordered companions."""

from __future__ import annotations

from typing import Any, Literal

import numpy as np
from ase.io import write
from pydantic import Field
from typing_extensions import TypedDict

from .contracts import Inputs, Parameters
from .path_constants import (
    CELL_TOLERANCE_A,
    DEFAULT_ENDPOINT_TOLERANCE_A,
    MAX_FRAMES,
    MAX_SITE_FRAMES,
)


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


class PathOptions(Parameters):
    n_images: int = Field(
        11, ge=2, le=MAX_FRAMES, description="Image count, including both endpoints."
    )
    site_map: dict[str, str] | None = Field(
        default=None, description="Complete source-to-target site IDs."
    )
    endpoint_tolerance_A: float = Field(DEFAULT_ENDPOINT_TOLERANCE_A, gt=0, le=0.1)


class RigidOptions(PathOptions):
    method: Literal["se3_screw", "com_so3", "slerp"] = "se3_screw"


class SitePair(Parameters):
    source_site_id: str
    target_site_id: str
    source_label: str
    target_label: str
    source_index: int
    target_index: int
    source_site_image: list[int]
    target_site_image: list[int]
    target_image: list[int]


FrameRow = TypedDict(
    "FrameRow",
    {
        "index": int,
        "lambda": float,
        "member": str,
        "native_member": str,
        "bounds_A": list[list[float]],
        "warnings": list[str],
        "hard_clash_count": int,
        "cell_A": list[list[float]],
        "pbc": list[bool],
    },
)


class PathData(Parameters):
    method: str
    parameter: Literal["lambda"]
    length_unit: Literal["angstrom"]
    trajectory: str
    frames: list[FrameRow]
    correspondence: list[SitePair]
    mapping_method: str
    endpoint_max_error_A: dict[str, float]
    diagnostics: dict[str, Any]


def endpoint_map(
    inputs: Inputs, options: PathOptions, *, reactive=False, variable_cell=False
):
    from molcrys_kit.constants.config import PARTIAL_OCCUPANCY_TOLERANCE

    from ..structure.correspondence import CorrespondenceRequest, resolve_correspondence

    a, b = inputs.snapshot, inputs.target_snapshot
    if a.pbc != b.pbc:
        raise ValueError("endpoint periodicity flags differ")
    if min(a.n_sites, b.n_sites) == 0 or a.n_sites != b.n_sites:
        raise ValueError("path endpoints require the same nonzero number of sites")
    if a.n_sites * options.n_images > MAX_SITE_FRAMES:
        raise ValueError(f"requested path exceeds {MAX_SITE_FRAMES} site-images")
    same_cell = np.allclose(a.lattice, b.lattice, rtol=0, atol=CELL_TOLERANCE_A)
    if not variable_cell and not same_cell:
        raise ValueError("this path requires identical endpoint cells")
    if variable_cell and not all(a.pbc):
        raise ValueError("the variable-cell model requires three periodic directions")
    if any(
        abs(s.occupancy - 1.0) > PARTIAL_OCCUPANCY_TOLERANCE or s.disorder_group
        for snap in (a, b)
        for s in snap.sites
    ):
        raise ValueError("path endpoints require an explicitly ordered realization")
    if not reactive and any(
        c.get_connectivity_report().regime == "extended"
        for c in (inputs.crystal, inputs.target)
    ):
        raise ValueError("molecular paths require finite molecular components")
    if reactive and options.site_map is None:
        raise ValueError("a reactive path requires a complete explicit site_map")
    # A graph match may have multiple equivalent atom or molecular assignments.
    # Comparison and interpolation must give the same answer to that question.
    mapping, method = resolve_correspondence(
        inputs,
        CorrespondenceRequest(site_map=options.site_map, match="unique_graph"),
        same_cell=same_cell,
    )
    if len(mapping) != a.n_sites:
        raise ValueError("path correspondence must cover every source and target site")
    target = {site.site_id: site for site in b.sites}
    order = np.asarray(
        [target[mapping[site.site_id]].global_index for site in a.sites], dtype=int
    )
    source_records = inputs.crystal.get_site_records()
    target_records = inputs.target.get_site_records()
    for record, j in zip(source_records, order):
        partner = target_records[j]
        if record.symbol != partner.symbol or record.isotope != partner.isotope:
            raise ValueError("mapped elements and isotope identities must agree")
        if (
            not reactive
            and record.formal_charge is not None
            and partner.formal_charge is not None
            and record.formal_charge != partner.formal_charge
        ):
            raise ValueError("mapped sites have different declared formal charges")
    if not reactive:

        def edges(snap, names):
            return sorted(
                (
                    min(names[e.left_site_id], names[e.right_site_id]),
                    max(names[e.left_site_id], names[e.right_site_id]),
                    e.role,
                )
                for e in snap.bonds
            )

        if edges(a, mapping) != edges(
            b, {site.site_id: site.site_id for site in b.sites}
        ):
            raise ValueError(
                "mapped endpoints differ in MCK bond connectivity or roles"
            )
    return order, method



def export_path(
    inputs,
    options,
    order,
    mapping_method,
    method,
    images,
    diagnostics,
    *,
    reactive=None,
):
    from .path_artifact import build_path_artifact, correspondence_rows
    from .path_codec import encode_frames, slice_trajectory_members
    from .path_diagnostics import collect_frame_diagnostics
    from .path_validation import validate_trajectory

    source, target = inputs.snapshot, inputs.target_snapshot
    inputs.check_cancelled()
    source_ids = [s.site_id for s in source.sites]
    raw_frames, errors, shifts, targets = validate_trajectory(
        inputs, options, order, images
    )
    target_ids = [s.site_id for s in targets]
    metadata = diagnostics.get("images", [])
    warnings_by_frame, clashes, clash_counts, clash = collect_frame_diagnostics(
        inputs, source_ids, images, raw_frames, metadata, reactive=reactive
    )
    files, _clean_frames, fractions = encode_frames(
        inputs, source, target, target_ids, method, raw_frames, reactive=reactive
    )
    flags = source.pbc
    rows = [
        {
            "index": i,
            "lambda": float(fraction),
            "member": f"frames/{i:04d}.cif",
            "native_member": f"frames/{i:04d}.extxyz",
            "bounds_A": [
                raw.positions.min(axis=0).tolist(),
                raw.positions.max(axis=0).tolist(),
            ],
            "warnings": warnings_by_frame[i],
            "hard_clash_count": clash_counts[i],
            "cell_A": raw.cell.array.tolist(),
            "pbc": list(flags),
        }
        for i, (fraction, raw) in enumerate(zip(fractions, raw_frames))
    ]
    files = slice_trajectory_members(inputs, files, rows, source_ids)
    pairs = correspondence_rows(source, targets, shifts)
    return build_path_artifact(
        inputs,
        options,
        method,
        mapping_method,
        files,
        rows,
        pairs,
        errors,
        diagnostics,
        clashes,
        clash,
    )
