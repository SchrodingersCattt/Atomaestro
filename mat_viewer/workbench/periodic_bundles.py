"""Build or inspect MolCrysKit's geometry-native structure and graph sidecar."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Any, Literal

import numpy as np
from pydantic import Field, model_validator

from ..operations.scientific_warnings import attach_scientific_warnings
from .contracts import Capability, Inputs, Parameters, Product
from .structural_edits import Basis, Image, Vector


MAX_ATOMS = 4096
MAX_INSTANCES = 2048
MAX_PREVIEW_ATOMS = 384
MAX_PREVIEW_EDGES = 256
MAX_MEMBER_BYTES = 12 * 1024 * 1024
MAX_IMAGE_WORK = 4_000_000
Format = Literal["cif", "extxyz", "xyz", "poscar"]


class Port(Parameters):
    port_id: str
    position: Vector
    faces: list[str] = []
    direction: Vector | None = None
    rule_ids: list[str] = []


class Fragment(Parameters):
    template_id: str
    symbols: Annotated[list[str], Field(min_length=1, max_length=MAX_ATOMS)]
    positions: list[Vector]
    ports: list[Port]
    explicit_connections: list[Annotated[list[int], Field(min_length=2, max_length=2)]] = []
    metadata: dict[str, Any] = {}


Interval = Annotated[list[float], Field(min_length=2, max_length=2)]


class Rule(Parameters):
    rule_id: str
    left_template: str
    left_port: str
    right_template: str
    right_port: str
    allowed_image_shifts: list[Image] = [[0, 0, 0]]
    distance_range: Interval | None = None
    angle_range_deg: Interval | None = None
    dihedral_range_deg: Interval | None = None


class Screw(Parameters):
    order: int = Field(ge=1, le=MAX_INSTANCES)
    axis: Vector
    angle_deg: float
    center: Vector = [0., 0., 0.]
    translation: Vector = [0., 0., 0.]
    max_instances: int = Field(default=MAX_INSTANCES, ge=1)


class Chain(Parameters):
    sequence: Annotated[list[str], Field(min_length=1, max_length=MAX_INSTANCES)]
    chain_count: int = Field(default=1, ge=1, le=MAX_INSTANCES)
    closure: Literal["translation", "screw"] = "translation"
    target_winding: Image | None = None
    instance_centers: list[Vector] | None = None
    chain_centers: list[Vector] | None = None
    screw: Screw | None = None
    seed: int = Field(default=0, ge=0)
    max_backtracks: int = Field(default=64, ge=0, le=256)
    min_distance: float = Field(default=.8, ge=0)
    tolerance: float = Field(default=1e-6, gt=0)


class ChainParameters(Parameters):
    cell: Basis | None = Field(default=None, description="Row-vector cell in Å. Defaults to the source cell when provided.")
    pbc: Annotated[list[bool], Field(min_length=3, max_length=3)] | None = None
    templates: Annotated[list[Fragment], Field(min_length=1, max_length=MAX_INSTANCES)]
    rules: Annotated[list[Rule], Field(max_length=MAX_INSTANCES)] = []
    spec: Chain
    format: Format = "cif"


class BundleParameters(Parameters):
    structure_base64: str = Field(max_length=4 * ((MAX_MEMBER_BYTES + 2) // 3),
                                  description="Exact structure file bytes, encoded as base64.")
    sidecar_base64: str | None = Field(default=None, max_length=4 * ((MAX_MEMBER_BYTES + 2) // 3),
                                      description="Exact bytes of the matching MolCrysKit JSON.")
    sidecar_text: str | None = Field(default=None, max_length=MAX_MEMBER_BYTES, description="Complete matching JSON as UTF-8 text.",
                                     json_schema_extra={"format": "multiline"})

    @model_validator(mode="after")
    def canonical_sidecar(self):
        if (self.sidecar_base64 is None) == (self.sidecar_text is None):
            raise ValueError("provide exactly one of sidecar_base64 and sidecar_text")
        if self.sidecar_text is not None:
            self.sidecar_base64 = base64.b64encode(self.sidecar_text.encode("utf-8")).decode("ascii")
            self.sidecar_text = None
        return self


class BundleReport(Parameters):
    atom_count: int
    chain_count: int
    cycle_rank: int
    winding_cycles: list[Image]
    closure: str
    graph_edge_count: int
    graph_edges: list[dict]
    instances: list[dict]
    segments: list[dict]
    validation: dict
    projection_member: str
    sidecar_member: str
    preview_image_member: str | None
    preview_extent: dict


def uploaded_pair(structure: Path, sidecar: Path) -> dict[str, str]:
    if any(path.stat().st_size > MAX_MEMBER_BYTES for path in (structure, sidecar)):
        raise ValueError("periodic bundle uploads have a 12 MiB limit per member")
    return {"structure_base64": base64.b64encode(structure.read_bytes()).decode("ascii"),
            "sidecar_base64": base64.b64encode(sidecar.read_bytes()).decode("ascii")}


def _budget(cell, pbc, radius, n_atoms):
    if not 1 <= n_atoms <= MAX_ATOMS:
        raise ValueError(f"periodic bundles accept 1 to {MAX_ATOMS} atoms")
    matrix = np.asarray(cell, dtype=float)
    if matrix.shape != (3, 3) or not np.isfinite(matrix).all() or not np.isfinite(radius) or radius < 0:
        raise ValueError("invalid cell or collision radius")
    inverse = np.linalg.inv(matrix)
    image_count = 1
    for axis, periodic in enumerate(pbc):
        if periodic:
            extent = radius * np.linalg.norm(inverse[:, axis])
            if not np.isfinite(extent) or extent > MAX_IMAGE_WORK:
                raise ValueError("cell and collision radius exceed the periodic image budget")
            image_count *= 2 * int(np.ceil(extent)) + 1
    if n_atoms * image_count > MAX_IMAGE_WORK:
        raise ValueError("cell and collision radius exceed the periodic image budget")


def _refused(exc):
    return Product({"refusal": {"type": type(exc).__name__, "message": str(exc)}}, status="rejected")


def _read_and_check(structure, sidecar):
    from molcrys_kit.analysis import validate_periodic_bundle
    from molcrys_kit.io import read_periodic_bundle
    from molcrys_kit.structures.periodic_geometry import FragmentInstance

    meta = json.loads(sidecar.read_bytes())
    if meta.get("schema") != "mck.periodic_bundle" or type(meta.get("version")) is not int or meta["version"] != 1:
        raise ValueError("a MolCrysKit periodic_bundle/v1 sidecar is required")
    required = ("cell", "pbc", "atom_records", "periodic_graph", "instances", "chain_count", "closure", "files")
    if any(name not in meta for name in required):
        raise ValueError("the periodic bundle sidecar is missing authoritative metadata")
    size = meta.get("atom_count")
    if type(size) is not int or len(meta["atom_records"]) != size:
        raise ValueError("sidecar atom count and atom records disagree")
    if not meta["files"].get("structure_sha256") and not meta["files"].get("extxyz_sha256"):
        raise ValueError("the periodic bundle sidecar must bind the structure SHA-256")
    _budget(meta["cell"], meta["pbc"], float(meta.get("min_distance") or 0), size)
    raw_graph = meta["periodic_graph"]
    if len(raw_graph["nodes"]) > MAX_INSTANCES or len(raw_graph["edges"]) > MAX_ATOMS:
        raise ValueError("periodic graph exceeds the workbench instance or edge budget")
    atoms, metadata = read_periodic_bundle(structure, sidecar)
    validation = validate_periodic_bundle(atoms, metadata)
    if (raw_graph.get("cycle_rank") != validation["cycle_rank"] or
            raw_graph.get("winding_cycles") != validation["winding_cycles"] or
            raw_graph.get("closure") != meta["closure"]):
        raise ValueError("stored graph closure, cycle rank or winding disagrees with MolCrysKit validation")
    instances = [
        FragmentInstance(**{**item, "rotation": tuple(tuple(row) for row in item["rotation"])})
        for item in meta["instances"]
    ]
    nodes = [i.instance_id for i in instances]
    names = {(i.chain_id, i.repeat_id): i.template_id for i in instances}
    if len(nodes) != len(set(nodes)) or set(nodes) != set(raw_graph["nodes"]) or len(names) != len(nodes):
        raise ValueError("periodic graph nodes and fragment instances disagree")
    atom_instances = {(int(a), int(b), str(c)) for a, b, c in zip(
        atoms.arrays["chain_id"], atoms.arrays["repeat_id"], atoms.arrays["fragment_id"])}
    if atom_instances != {(a, b, c) for (a, b), c in names.items()}:
        raise ValueError("fragment instances disagree with atom identity arrays")
    if meta["chain_count"] != len({i.chain_id for i in instances}):
        raise ValueError("chain count disagrees with fragment instances")
    return atoms, metadata, validation


def _bundle_result(structure, sidecar):
    from .periodic_preview import graph_projection

    atoms, metadata, validation = _read_and_check(structure, sidecar)
    graph = metadata["periodic_graph"]
    members = {"bundle/" + structure.name: structure.read_bytes(), "bundle/structure.json": sidecar.read_bytes()}
    segments, preview = graph_projection(atoms, metadata)
    image = None
    if preview is not None:
        image = "bundle/graph.png"
        members[image] = preview
    warnings = ["The structure and JSON are a pair. The sidecar preserves graph images, atom identities and transforms."]
    if preview is None:
        warnings.append(f"Inline rendering is limited to {MAX_PREVIEW_ATOMS} atoms. The archive contains the full geometry.")
    return Product(
        {"atom_count": len(atoms), "chain_count": metadata["chain_count"], "cycle_rank": validation["cycle_rank"],
         "winding_cycles": validation["winding_cycles"], "closure": graph["closure"],
         "graph_edge_count": len(graph["edges"]), "graph_edges": graph["edges"][:MAX_PREVIEW_EDGES],
         "instances": metadata["instances"][:MAX_PREVIEW_EDGES], "segments": segments,
         "validation": validation, "projection_member": "bundle/" + structure.name,
         "sidecar_member": "bundle/structure.json", "preview_image_member": image,
         "preview_extent": {"shown_edges": len(segments), "total_edges": len(graph["edges"]),
                            "shown_instances": min(MAX_PREVIEW_EDGES, len(metadata["instances"])),
                            "total_instances": len(metadata["instances"]), "endpoints": "fragment centroids"}},
        files=members, warnings=warnings, status="constructed",
    )


@attach_scientific_warnings
def inspect_bundle(_inputs: Inputs, params: BundleParameters) -> Product:
    try:
        sidecar_data = base64.b64decode(params.sidecar_base64, validate=True)
        if len(sidecar_data) > MAX_MEMBER_BYTES:
            raise ValueError("sidecar exceeds the 12 MiB member limit")
        metadata = json.loads(sidecar_data)
        if not isinstance(metadata, dict) or not isinstance(metadata.get("files"), dict):
            raise ValueError("choose the matching MolCrysKit structure.json")
        suffix = {"cif": ".cif", "extxyz": ".extxyz", "xyz": ".xyz", "poscar": ".vasp"}[metadata["files"]["format"]]
        raw = base64.b64decode(params.structure_base64, validate=True)
        if not raw or len(raw) > MAX_MEMBER_BYTES:
            raise ValueError("empty or oversized structure member")
        with TemporaryDirectory() as folder:
            # Never resolve a filename supplied by companion metadata.
            structure = Path(folder) / ("structure" + suffix)
            sidecar = Path(folder) / "structure.json"
            structure.write_bytes(raw)
            sidecar.write_bytes(sidecar_data)
            product = _bundle_result(structure, sidecar)
            product.status = "reported"
            return product
    except (ValueError, KeyError, TypeError, IndexError, np.linalg.LinAlgError) as exc:
        return _refused(exc)


@attach_scientific_warnings
def build_chains(inputs: Inputs, params: ChainParameters) -> Product:
    from molcrys_kit.cli.periodic_chain_cmd import load_chain_request
    from molcrys_kit.io import write_periodic_bundle
    from molcrys_kit.operations import build_periodic_chains

    request = params.model_dump(exclude_none=True, exclude={"format"})
    try:
        if params.cell is None and inputs.snapshot is None:
            raise ValueError("a standalone chain request must supply its row-vector cell")
        cell = params.cell if params.cell is not None else inputs.snapshot.lattice
        pbc = params.pbc if params.pbc is not None else (inputs.snapshot.pbc if inputs.snapshot else (True,) * 3)
        counts = {fragment.template_id: len(fragment.symbols) for fragment in params.templates}
        if len(params.spec.sequence) * params.spec.chain_count > MAX_INSTANCES:
            raise ValueError("chain request exceeds the fragment instance limit")
        count = sum(counts[name] for name in params.spec.sequence) * params.spec.chain_count
        _budget(cell, pbc, params.spec.min_distance, count)
        with TemporaryDirectory() as folder:
            config = Path(folder) / "request.json"
            config.write_text(json.dumps(request), encoding="utf-8")
            _, templates, rules, spec = load_chain_request(config)
            bundle = build_periodic_chains(templates, rules, cell, pbc, spec)
            structure, sidecar = write_periodic_bundle(bundle, Path(folder) / "native", format=params.format)
            return _bundle_result(structure, sidecar)
    except (ValueError, KeyError, TypeError, IndexError, np.linalg.LinAlgError) as exc:
        return _refused(exc)


SPECS = (
    Capability("build_periodic_chains", "Build periodic fragment chains", "PeriodicBundle", ChainParameters,
               build_chains, ("molcrys_kit.operations.build_periodic_chains",
                              "molcrys_kit.io.write_periodic_bundle", "molcrys_kit.analysis.validate_periodic_bundle"),
               data_model=BundleReport, source_optional=True, input_kind="ConstructionRequest"),
    Capability("inspect_periodic_bundle", "Open a structure and its periodic graph", "PeriodicBundle",
               BundleParameters, inspect_bundle, ("molcrys_kit.io.read_periodic_bundle",
                                                  "molcrys_kit.analysis.validate_periodic_bundle"),
               data_model=BundleReport, source_optional=True, input_kind="PeriodicBundle"),
)
