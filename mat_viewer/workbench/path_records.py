"""Transport MCK path geometry, its verified endpoint map and ordered companions."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Literal

import numpy as np
from ase import Atoms
from ase.io import write
from pydantic import Field
from typing_extensions import TypedDict

from ..effects.analysis import minimum_image_distances
from .artifacts import encoded
from .contracts import Inputs, Parameters, Product


MAX_FRAMES = 256
MAX_SITE_FRAMES = 100_000
CELL_TOLERANCE_A = 1.0e-7
DEFAULT_ENDPOINT_TOLERANCE_A = 1.0e-5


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
    source_index: int
    target_index: int
    target_image: list[int]


FrameRow = TypedDict(
    "FrameRow",
    {"index": int, "lambda": float, "member": str, "warnings": list[str]},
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
    from .comparison import CompareOptions, correspondence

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
        abs(s.occupancy - 1.0) > 1.0e-6 or s.disorder_group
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
    mapping, method = correspondence(
        inputs,
        CompareOptions(
            site_map=options.site_map, match="unique_graph", include_interactions=False
        ),
        same_cell,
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


def _handedness_checks(source):
    """Monitor the signed geometry of mapped tetrahedral covalent neighborhoods."""
    from molcrys_kit.operations import SignedVolumeCoordinate

    adjacent = {}
    for edge in source.bonds:
        if edge.role == "covalent":
            i, j = edge.left_global_index, edge.right_global_index
            adjacent.setdefault(i, set()).add(j)
            adjacent.setdefault(j, set()).add(i)
    return [
        (center, SignedVolumeCoordinate(*sorted(neighbors)))
        for center, neighbors in adjacent.items()
        if len(neighbors) == 4
    ]


def _projection(raw, source, target_ids, *, molecular):
    """Keep only geometric trajectory data and explicit source/target identity."""
    atoms = Atoms(
        numbers=raw.numbers, positions=raw.positions, cell=raw.cell, pbc=raw.pbc
    )
    atoms.set_masses(raw.get_masses())
    atoms.new_array(
        "mck_atom_id", np.asarray([s.site_id for s in source.sites], dtype=str)
    )
    atoms.new_array("target_site_id", np.asarray(target_ids, dtype=str))
    atoms.new_array("label", np.asarray([s.label for s in source.sites], dtype=str))
    key = "molecule_index" if molecular else "reactant_molecule_index"
    atoms.new_array(
        key, np.asarray([s.molecule_index for s in source.sites], dtype=int)
    )
    return atoms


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
    from molcrys_kit.io import write_extxyz
    from molcrys_kit.structures import MolecularCrystal

    source, target = inputs.snapshot, inputs.target_snapshot
    targets = [target.sites[i] for i in order]
    source_ids = [s.site_id for s in source.sites]
    target_ids = [s.site_id for s in targets]
    if len(images) != options.n_images:
        raise ValueError("upstream path did not return the requested frame count")
    raw_frames = [
        image if isinstance(image, Atoms) else image.to_ase() for image in images
    ]
    source_symbols = [s.symbol for s in source.sites]
    flags = source.pbc
    for frame in raw_frames:
        if frame.get_chemical_symbols() != source_symbols or tuple(frame.pbc) != flags:
            raise ValueError("upstream path changed element order or periodicity")
        frame_ids = frame.arrays.get("mck_atom_id")
        if frame_ids is not None and list(frame_ids) != source_ids:
            raise ValueError("upstream path changed the ordered source sites")
        if (
            not np.isfinite(frame.positions).all()
            or not np.isfinite(frame.cell).all()
            or frame.cell.rank != 3
        ):
            raise ValueError(
                "every frame requires finite coordinates and a full-rank cell"
            )
    errors = {}
    for key, frame, sites, cell in (
        ("source", raw_frames[0], source.sites, source.lattice),
        ("target", raw_frames[-1], targets, target.lattice),
    ):
        if not np.allclose(frame.cell, cell, rtol=0, atol=CELL_TOLERANCE_A):
            raise ValueError(f"generated {key} cell differs from the endpoint")
        delta = frame.positions - np.asarray([s.cartesian for s in sites])
        errors[key] = float(max(minimum_image_distances(delta, cell, flags)))
        if errors[key] > options.endpoint_tolerance_A:
            raise ValueError(
                f"{key} endpoint error {errors[key]:.6g} Å exceeds {options.endpoint_tolerance_A:g} Å"
            )
    shifts = np.rint(delta @ np.linalg.inv(target.lattice)).astype(int)
    shifts[:, ~np.asarray(flags, bool)] = 0
    checked = _handedness_checks(source) if reactive is None else []
    signs = {}
    files, rows, clean_frames = {}, [], []
    metadata = diagnostics.get("images", [])
    for i, (fraction, raw) in enumerate(
        zip(np.linspace(0.0, 1.0, len(raw_frames)), raw_frames)
    ):
        for center, coordinate in checked:
            volume, _ = coordinate.value_and_gradient(raw.positions, raw.cell, raw.pbc)
            if i == 0:
                signs[center] = np.sign(volume) if abs(volume) > 1.0e-8 else 0
            elif signs[center] and volume * signs[center] <= 1.0e-8:
                raise ValueError(
                    f"mapped tetrahedral geometry at {source_ids[center]} changes handedness in frame {i}"
                )
        atoms = _projection(raw, source, target_ids, molecular=reactive is None)
        atoms.info.update(path_lambda=float(fraction), path_frame_index=i)
        member = f"frames/{i:04d}.cif"
        cif = BytesIO()
        write(
            cif,
            atoms,
            format="cif",
            wrap=False,
            loop_keys={"atomaestro_source_index": [range(len(atoms))]},
        )
        files[member] = cif.getvalue().replace(b"\r\n", b"\n")
        new_contacts = metadata[i].get("new_contacts", []) if metadata else []
        warnings = (
            [f"{len(new_contacts)} new geometric contacts"] if new_contacts else []
        )
        rows.append(
            {
                "index": i,
                "lambda": float(fraction),
                "member": member,
                "warnings": warnings,
            }
        )
        clean_frames.append(atoms)

    with TemporaryDirectory() as directory:
        path = Path(directory) / "path.extxyz"
        if reactive is None:
            projected = [
                MolecularCrystal.from_ase_atoms(atoms) for atoms in clean_frames
            ]
            write_extxyz(
                projected,
                str(path),
                info=[a.info for a in clean_frames],
                write_results=False,
            )
        else:
            from dataclasses import replace
            from molcrys_kit.operations import write_reactive_path

            write_reactive_path(replace(reactive, images=clean_frames), path)
            files["reactive.json"] = (
                path.with_suffix(".json").read_bytes().replace(b"\r\n", b"\n")
            )
        files["path.extxyz"] = path.read_bytes().replace(b"\r\n", b"\n")
    pairs = [
        {
            "source_site_id": a.site_id,
            "target_site_id": b.site_id,
            "source_index": a.global_index,
            "target_index": b.global_index,
            "target_image": shift.tolist(),
        }
        for a, b, shift in zip(source.sites, targets, shifts)
    ]
    data = {
        "method": method,
        "parameter": "lambda",
        "length_unit": "angstrom",
        "trajectory": "path.extxyz",
        "frames": rows,
        "correspondence": pairs,
        "mapping_method": mapping_method,
        "endpoint_max_error_A": errors,
        "diagnostics": diagnostics,
    }
    files["path.json"] = encoded(data)
    return Product(data, files=files, status="constructed")
