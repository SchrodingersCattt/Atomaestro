"""Write CIF frames, ExtXYZ or reactive-path trajectories, and slice ZIP members."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote

import numpy as np
from ase import Atoms
from ase.io import write


def project_frame(raw, source, target_ids, *, molecular):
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


def write_cif_frame(atoms):
    cif = BytesIO()
    write(
        cif,
        atoms,
        format="cif",
        wrap=False,
        loop_keys={"atomaestro_source_index": [range(len(atoms))]},
    )
    return cif.getvalue().replace(b"\r\n", b"\n")


def encode_frames(inputs, source, target, target_ids, method, raw_frames, *, reactive=None):
    """Project each frame, write CIF members and the ExtXYZ or reactive codec."""
    files, clean_frames, fractions = {}, [], []
    for i, (fraction, raw) in enumerate(
        zip(np.linspace(0.0, 1.0, len(raw_frames)), raw_frames)
    ):
        inputs.check_cancelled()
        atoms = project_frame(raw, source, target_ids, molecular=reactive is None)
        atoms.info.update(
            path_lambda=float(fraction),
            path_frame_index=i,
            path_method=method,
            source_fingerprint=source.fingerprint,
            target_fingerprint=target.fingerprint,
            site_id_encoding="percent-utf8",
        )
        member = f"frames/{i:04d}.cif"
        files[member] = write_cif_frame(atoms)
        clean_frames.append(atoms)
        fractions.append(float(fraction))

    with TemporaryDirectory() as directory:
        inputs.check_cancelled()
        path = Path(directory) / "path.extxyz"
        if reactive is None:
            from molcrys_kit.io import write_extxyz
            from molcrys_kit.structures import MolecularCrystal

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
    return files, clean_frames, fractions


def slice_trajectory_members(inputs, files, rows, source_ids):
    """Keep the exact upstream frame including identity columns as one ZIP member."""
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
    return files
