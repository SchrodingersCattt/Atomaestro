"""Preflight scientific file projections and export the exact audited bytes."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

import numpy as np
from pydantic import Field

from ..operations.scientific_warnings import capture_scientific_warnings
from .contracts import Capability, Inputs, Parameters, Product
from .io_fidelity import FieldFidelity, fidelity, operation_set, symmetry
from ..effects.native_io import native_bytes, read_native


class ExportOptions(Parameters):
    format: Literal["native", "cif", "extxyz", "poscar", "xyz"] = "cif"
    mode: Literal["preflight", "export"] = "preflight"
    representation: Literal["p1", "asu"] = Field(
        default="p1", description="CIF crystallographic representation."
    )
    strict: bool = Field(
        default=False,
        description="Refuse a projection if any source evidence changes or is lost.",
    )


class SourceDescription(Parameters):
    format: str
    frame_ref: str
    sites: int
    molecules: int
    pbc: list[bool]
    elements: dict[str, int]
    partial_sites: int
    explicit_formal_charges: int
    isotopic_sites: int
    anisotropic_sites: int
    symmetry_operations: int
    interpretation: str
    source_constraints: list[str]


class ExportReport(Parameters):
    source: SourceDescription
    format: str
    representation: str | None
    mode: str
    outcome: Literal["preserved", "lossy", "refused"]
    fields: list[FieldFidelity]
    reason: str | None = None
    projection_member: str | None = None
    native_member: str | None = None


class CompletedExport(ExportReport):
    outcome: Literal["preserved", "lossy"]


class RefusedExport(ExportReport):
    outcome: Literal["refused"]
    reason: str
    native_member: None = None
    projection_member: None = None


_INPUT_LIMITATIONS = {
    "xyz": [
        "Plain XYZ supplies species and Cartesian coordinates. The file does not declare a cell, bonds or refined site annotations."
    ],
    "vasp": [
        "POSCAR supplies a periodic lattice and positions. Molecular partitioning and chemical bonds are perceived by MolCrysKit."
    ],
    "extxyz": [
        "The frame header and named atomic columns determine which external scientific fields are available."
    ],
}


def source_description(inputs):
    provenance = dict(inputs.snapshot.provenance)
    path = provenance.get("path") or provenance.get("cif_path")
    fmt = provenance.get("source_format")
    if not fmt and path:
        fmt = (
            "vasp"
            if Path(path).name.upper() in {"POSCAR", "CONTCAR"}
            else Path(path).suffix.lstrip(".").lower()
        )
    fmt = fmt or (
        "scientific revision"
        if inputs.snapshot.ref.revision != 1
        else "registered structure"
    )
    records = inputs.crystal.get_site_records()
    return SourceDescription(
        format=fmt,
        frame_ref=inputs.snapshot.ref.frame_ref,
        sites=len(records),
        molecules=len(inputs.crystal.molecules),
        pbc=list(map(bool, inputs.crystal.pbc)),
        elements=dict(Counter(s.symbol for s in records)),
        partial_sites=sum(s.occupancy != 1.0 for s in records),
        explicit_formal_charges=sum(s.formal_charge is not None for s in records),
        isotopic_sites=sum(s.isotope is not None for s in records),
        anisotropic_sites=sum(s.u_cart_A2 is not None for s in records),
        symmetry_operations=len(operation_set(inputs.crystal)),
        interpretation="full-cell source sites"
        if all(inputs.crystal.pbc)
        else "source Cartesian model with explicit PBC mask",
        source_constraints=_INPUT_LIMITATIONS.get(fmt, []),
    )


def _project(inputs: Inputs, options: ExportOptions, directory: Path):
    from ase.io import read as ase_read, write as ase_write
    from molcrys_kit.io import (
        read_extxyz,
        read_mol_crystal,
        read_poscar,
        write_cif,
        write_extxyz,
        write_poscar,
    )
    from molcrys_kit.structures import MolecularCrystal

    crystal = inputs.crystal
    fmt = options.format
    if fmt != "cif" and options.representation != "p1":
        raise ValueError("ASU representation applies to CIF output")
    if fmt in {"poscar", "cif"} and np.linalg.matrix_rank(crystal.lattice) != 3:
        raise ValueError(f"{fmt} requires a full-rank source cell")
    if fmt == "native":
        content = native_bytes(crystal, inputs.snapshot)
        return "structure.native.json", content, read_native(content)[0]
    if fmt == "cif":
        kwargs = {}
        if options.representation == "asu":
            from molcrys_kit.operations import prepare_construction_context

            if not all(crystal.pbc) or len(operation_set(crystal)) < 2:
                raise ValueError(
                    "true ASU export needs a validated non-P1 source symmetry and three periodic directions"
                )
            kwargs["symmetry"] = prepare_construction_context(
                crystal.lattice, symmetry(crystal)
            )
        text = write_cif(crystal, representation=options.representation, **kwargs)
        readback = read_mol_crystal(cif_text=text)
        if options.representation == "asu":
            # The forward writer intentionally emits P1 for a materialized
            # realization. Such a file cannot satisfy a true ASU request.
            declared = readback.metadata.get("crystal_symmetry")
            if len(getattr(declared, "operations", ())) != len(operation_set(crystal)):
                raise ValueError(
                    "the CIF did not declare the requested non-P1 operation set"
                )
        return "structure.cif", text.encode("utf-8"), readback
    if fmt == "extxyz":
        path = directory / "structure.extxyz"
        write_extxyz(crystal, str(path))
        return path.name, path.read_bytes(), read_extxyz(str(path), index=0)
    if fmt == "poscar":
        path = directory / "POSCAR"
        text = write_poscar(crystal, sort=False)
        path.write_bytes(text.encode("utf-8"))
        return path.name, path.read_bytes(), read_poscar(str(path))
    path = directory / "structure.xyz"
    ase_write(path, crystal.to_ase(), format="xyz")
    return (
        path.name,
        path.read_bytes(),
        MolecularCrystal.from_ase(ase_read(path, format="xyz")),
    )


def scientific_io(inputs: Inputs, options: ExportOptions):
    from ..effects.crystal_codec import MAX_MEMBER_BYTES

    report = ExportReport(
        source=source_description(inputs),
        format=options.format,
        representation=options.representation if options.format == "cif" else None,
        mode=options.mode,
        outcome="refused",
        fields=[],
    )
    files = {}
    with capture_scientific_warnings() as caught, TemporaryDirectory() as directory:
        try:
            if inputs.snapshot.n_sites > 10_000:
                raise ValueError(
                    "scientific file preflight supports at most 10,000 source sites"
                )
            name, content, restored = _project(inputs, options, Path(directory))
            if len(content) > MAX_MEMBER_BYTES:
                raise ValueError("projected file exceeds the scientific archive limit")
            report.fields = fidelity(inputs, restored, options.format)
            losses = [
                f.field
                for f in report.fields
                if f.status not in {"absent", "preserved"}
            ]
            if options.representation == "asu" and any(
                key in losses
                for key in ("elements", "positions", "refined_occupancies")
            ):
                raise ValueError(
                    "ASU expansion failed to reproduce the source species, periodic positions or occupancies"
                )
            if options.strict and losses:
                raise ValueError(
                    "strict projection refused the following fields: "
                    + ", ".join(losses)
                )
            report.outcome = "lossy" if losses else "preserved"
            if options.mode == "export":
                report.native_member = "inputs/0.json"
                if options.format == "native":
                    report.projection_member = report.native_member
                else:
                    files[name] = content
                    report.projection_member = name
        except (ValueError, TypeError, KeyError, OSError, np.linalg.LinAlgError) as exc:
            report.reason = str(exc)
            report.outcome = "refused"
    return Product(
        report.model_dump(),
        files=files,
        warnings=list(caught),
        status="rejected" if report.outcome == "refused" else "reported",
    )


SCIENTIFIC_IO = Capability(
    "scientific_io",
    "Structure export and fidelity",
    "AnalysisReport",
    ExportOptions,
    scientific_io,
    data_model=CompletedExport, rejected_model=RefusedExport,
)
