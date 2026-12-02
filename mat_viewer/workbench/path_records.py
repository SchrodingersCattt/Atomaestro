"""Transport MCK path geometry, its verified endpoint map and ordered companions."""

from __future__ import annotations

from io import BytesIO
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Literal
from urllib.parse import quote

import numpy as np
from ase import Atoms
from ase.io import write
from pydantic import Field
from typing_extensions import TypedDict

from ..effects.analysis import minimum_image_distances
from ..effects.crystal_codec import encode_json as encoded
from .contracts import Inputs, Parameters, Product


MAX_FRAMES = 256
MAX_SITE_FRAMES = 100_000
CELL_TOLERANCE_A = 1.0e-7
DEFAULT_ENDPOINT_TOLERANCE_A = 1.0e-5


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
    # ExtXYZ per-atom text uses whitespace-delimited fields. The table in path.json
    # carries the literal CIF labels and IDs, including quotes, blanks and Unicode.
    for key, values in (
        ("mck_atom_id", [s.site_id for s in source.sites]),
        ("target_site_id", target_ids),
    ):
        atoms.new_array(
            key, np.asarray([quote(value, safe=":@") for value in values], dtype=str)
        )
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
    from molcrys_kit.analysis import check_hard_clash
    from molcrys_kit.io import write_extxyz
    from molcrys_kit.structures import MolecularCrystal

    source, target = inputs.snapshot, inputs.target_snapshot
    inputs.check_cancelled()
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
    clashes = []
    metadata = diagnostics.get("images", [])
    for i, (fraction, raw) in enumerate(
        zip(np.linspace(0.0, 1.0, len(raw_frames)), raw_frames)
    ):
        inputs.check_cancelled()
        for center, coordinate in checked:
            volume, _ = coordinate.value_and_gradient(raw.positions, raw.cell, raw.pbc)
            if i == 0:
                signs[center] = np.sign(volume) if abs(volume) > 1.0e-8 else 0
            elif signs[center] and volume * signs[center] <= 1.0e-8:
                raise ValueError(
                    f"mapped tetrahedral geometry at {source_ids[center]} changes handedness in frame {i}"
                )
        atoms = _projection(raw, source, target_ids, molecular=reactive is None)
        atoms.info.update(
            path_lambda=float(fraction),
            path_frame_index=i,
            path_method=method,
            source_fingerprint=source.fingerprint,
            target_fingerprint=target.fingerprint,
            site_id_encoding="percent-utf8",
        )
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
        # MCK's atom-level hard-clash check uses coordinates, cell and PBC.
        clash = check_hard_clash(images[i])
        if not clash.passed:
            warnings.append(clash.message)
            clashes.append(
                {
                    "index": i,
                    "pairs": [
                        {
                            "source_site_ids": [source_ids[first], source_ids[second]],
                            "distance_A": distance,
                        }
                        for first, second, distance in clash.details["pairs"][:32]
                    ],
                    "clash_count": clash.details["clash_count"],
                }
            )
        rows.append(
            {
                "index": i,
                "lambda": float(fraction),
                "member": member,
                "native_member": f"frames/{i:04d}.extxyz",
                "bounds_A": [raw.positions.min(axis=0).tolist(), raw.positions.max(axis=0).tolist()],
                "warnings": warnings,
                "hard_clash_count": clash.details["clash_count"],
                "cell_A": raw.cell.array.tolist(),
                "pbc": list(flags),
            }
        )
        clean_frames.append(atoms)

    with TemporaryDirectory() as directory:
        inputs.check_cancelled()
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
    # Keep the exact upstream frame including identity columns, the
    # unwrapped coordinates and lambda. A slider reads one ZIP member.
    trajectory = files["path.extxyz"]
    stream = BytesIO(trajectory)
    for row in rows:
        inputs.check_cancelled()
        start = stream.tell()
        if int(stream.readline()) != len(source_ids):
            raise ValueError("exported trajectory has a different site count")
        for _ in range(len(source_ids) + 1):  # header plus one row per site
            if not stream.readline():
                raise ValueError("exported trajectory has an incomplete frame")
        files[row["native_member"]] = trajectory[start:stream.tell()]
    if stream.read().strip():
        raise ValueError("exported trajectory contains unexpected trailing frames")
    pairs = [
        {
            "source_site_id": a.site_id,
            "target_site_id": b.site_id,
            "source_label": a.label,
            "target_label": b.label,
            "source_index": a.global_index,
            "target_index": b.global_index,
            "source_site_image": list(a.image_shift),
            "target_site_image": list(b.image_shift),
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
        "diagnostics": {
            **diagnostics,
            "hard_clashes": clashes,
            "hard_clash_scale": clash.details["scale_used"],
            "hard_clash_tolerance_A": clash.details["tolerance_used"],
        },
    }
    files["path.json"] = encoded(
        {
            "schema": "atomaestro.path/v1",
            **data,
            "parameters": options.model_dump(mode="json"),
            "source_fingerprint": source.fingerprint,
            "target_fingerprint": target.fingerprint,
            "molcryskit_version": version("molcrys-kit"),
        }
    )
    return Product(data, files=files, status="constructed")
