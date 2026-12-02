"""MolCrysKit symmetry construction, average models and explicit realizations."""

from __future__ import annotations

import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Any, Literal

import numpy as np
from pydantic import Field

from ..operations.scientific_warnings import attach_scientific_warnings
from .contracts import Capability, Inputs, Parameters, Product, structure_outcome
from .structural_edits import Basis, Image, Vector


MAX_SITES = 2048
MAX_POSES = 64
MAX_OPERATIONS = 192
MAX_COMPANION_BYTES = 12 * 1024 * 1024


class SourceTemplate(Parameters):
    identifier: str
    source_site_id: str = Field(description="Select the complete source molecule containing this stable site ID.")
    chemical_identity: str | None = None


class TemplateBond(Parameters):
    left: int = Field(ge=0)
    right: int = Field(ge=0)
    image_shift: Image = [0, 0, 0]
    order: float | None = None
    bond_type: str | None = None
    kind: str | None = None
    order_known: bool | None = None
    bond_type_known: bool | None = None


class ExplicitTemplate(Parameters):
    identifier: str
    symbols: Annotated[list[str], Field(min_length=1, max_length=MAX_SITES)]
    positions_A: list[Vector]
    bonds: list[TemplateBond] = []
    isotopes: list[int] | None = None
    formal_charges: list[int | None] | None = None
    stereochemistry: list[str] | None = None
    chemical_identity: str | None = None


class Pose(Parameters):
    template: str
    anchor_fractional: Vector
    orientation: Basis = [[1., 0., 0.], [0., 1., 0.], [0., 0., 1.]]
    anchor: int | Literal["geometric_center", "center_of_mass"] | Vector = "geometric_center"
    occupation: float = Field(default=1.0, ge=0, le=1)
    species: str | None = None


class Forward(Parameters):
    cell: Basis | None = Field(default=None, description="Row-vector cell in Å; defaults to the source lattice.")
    operations_xyz: Annotated[list[str], Field(min_length=1, max_length=MAX_OPERATIONS)] | None = None
    space_group_number: int | None = Field(default=None, ge=1, le=230)
    space_group_symbol: str | None = None
    hall_symbol: str | None = None
    setting: str | None = None
    origin_choice: str | None = None
    basis: str | None = None
    chemistry_policy: Literal["unspecified", "enantiopure", "racemic"] = "unspecified"
    tolerance_A: float | None = Field(default=None, gt=0)
    fractional_tolerance: float | None = Field(default=None, gt=0)
    templates: Annotated[list[SourceTemplate | ExplicitTemplate], Field(min_length=1, max_length=MAX_POSES)]
    poses: Annotated[list[Pose], Field(min_length=1, max_length=MAX_POSES)]
    expected_formula: dict[str, float] | None = None
    formula_unit: dict[str, int] | None = None
    Z: int | None = Field(default=None, ge=1)
    expected_charge: float | None = None


class Ordered(Forward):
    reject_contacts: bool = False


class Statistical(Forward):
    center_occupation: float | None = Field(default=None, ge=0, le=1)
    center_occupancies: dict[str, float] | None = None
    correlation_status: str = "local-only"
    correlations: dict[str, Any] | None = None


class Realization(Parameters):
    average_cif: str = Field(max_length=MAX_COMPANION_BYTES, description="Exact UTF-8 CIF paired with this companion.",
                             json_schema_extra={"format": "multiline"})
    companion_text: str = Field(max_length=MAX_COMPANION_BYTES, description="Versioned MCK statistical companion JSON.",
                                json_schema_extra={"format": "multiline"})
    selections: dict[str, str] = Field(description="One positive-weight alternative ID for each orbit, including any vacancy.")
    reject_contacts: bool = False


class OrderedReport(Parameters):
    representation: str
    source_space_group: int | None
    realized_operations: int
    realized_symmetry: dict
    site_count: int
    pose_analyses: list[dict]
    members: list[dict]
    composition_accounting: dict
    selected_alternatives: dict[str, str]
    projection_member: str
    asu_member: str | None
    symmetry_layers: list[dict]
    preview_image_member: str | None


class AverageReport(Parameters):
    representation: Literal["statistical_average"]
    source_space_group: int | None
    operations: int
    expected_formula: dict[str, float]
    pose_analyses: list[dict]
    orbits: dict[str, list[dict]]
    average_sites: list[dict]
    constraints: dict
    projection_member: str
    sidecar_member: str
    asu_member: str
    asu_sidecar_member: str
    preview_image_member: str | None


def _context(inputs, params):
    from molcrys_kit.operations import prepare_construction_context
    from molcrys_kit.structures.symmetry import CrystalSymmetry, FractionalAffineOperation
    from pymatgen.core.operations import SymmOp
    from pymatgen.symmetry.groups import SpaceGroup

    names = ("space_group_number", "space_group_symbol", "hall_symbol")
    labels = {key: getattr(params, key) for key in names}
    if params.operations_xyz:
        symops = [SymmOp.from_xyz_str(x) for x in params.operations_xyz]
    elif params.space_group_number is not None or params.space_group_symbol is not None:
        group = (SpaceGroup(params.space_group_symbol) if params.space_group_symbol is not None
                 else SpaceGroup.from_int_number(params.space_group_number))
        symops = sorted(group.symmetry_ops, key=lambda item: item.as_xyz_str())
    else:
        symmetry = inputs.crystal.metadata.get("crystal_symmetry")
        if isinstance(symmetry, dict):
            ops = [FractionalAffineOperation(**{k: item[k] for k in
                   ("rotation", "translation", "index", "xyz", "source", "space_group_number") if k in item})
                   for item in symmetry["operations"]]
            symmetry = CrystalSymmetry(tuple(ops), **{k: symmetry.get(k) for k in names})
        if not isinstance(symmetry, CrystalSymmetry):
            raise ValueError("supply symmetry operations or a space group for a source without declared symmetry")
        if params.hall_symbol is not None and params.hall_symbol != symmetry.hall_symbol:
            raise ValueError("supply explicit operations when overriding the source Hall setting")
        symops = None
    if symops is not None:
        symmetry = CrystalSymmetry(tuple(FractionalAffineOperation(
            op.rotation_matrix, op.translation_vector, xyz=op.as_xyz_str(), index=i, source="workbench")
            for i, op in enumerate(symops)), **labels)
    options = params.model_dump(include={"setting", "origin_choice", "basis", "tolerance_A",
                                         "fractional_tolerance", "chemistry_policy"}, exclude_none=True)
    return prepare_construction_context(params.cell or inputs.snapshot.lattice, symmetry, **options)


def _templates(inputs, params):
    from ase import Atoms
    from molcrys_kit.operations import MolecularTemplate
    from molcrys_kit.constants.config import KEY_FRAC_X, KEY_FRAC_Y, KEY_FRAC_Z, KEY_U_CART, KEY_UISO

    templates, origins = {}, {}
    for item in params.templates:
        if item.identifier in templates:
            raise ValueError(f"duplicate molecular template {item.identifier}")
        if isinstance(item, SourceTemplate):
            index = inputs.snapshot.site(item.source_site_id).molecule_index
            if any(c.molecule_index == index and c.rank for c in inputs.crystal.get_connectivity_report().components):
                raise ValueError("a source molecular template requires a finite MolCrysKit graph component")
            atoms = inputs.crystal.molecules[index].copy()
            source = sorted((s for s in inputs.snapshot.sites if s.molecule_index == index), key=lambda s: s.local_index)
            if any(s.occupancy != 1 for s in source):
                raise ValueError("a source molecular template must be an ordered realization")
            origins[item.identifier] = [s.site_id for s in source]
            # MCK's CIF reader inserts NaN arrays for entirely absent ADPs.
            # Its companion accepts finite JSON only. Retain every measured
            # field, including partially populated arrays that must be refused
            # if the upstream companion cannot represent them.
            for key in (KEY_UISO, KEY_U_CART):
                values = atoms.arrays.get(key)
                if values is not None and np.isnan(values).all():
                    atoms.set_array(key, None)
            # Source refinement row numbers and lab-frame bond vectors refer
            # to the old placement. MCK's copied molecule graph carries its
            # topology into MolecularTemplate; the builder emits fresh edges
            # and site identities for each new pose and symmetry operation.
            for key in ("atom_indices", "bond_records", "bond_pairs"):
                atoms.info.pop(key, None)
            for key in (KEY_FRAC_X, KEY_FRAC_Y, KEY_FRAC_Z):
                atoms.set_array(key, None)
            template = MolecularTemplate(atoms, identifier=item.identifier, chemical_identity=item.chemical_identity)
        else:
            atoms = Atoms(symbols=item.symbols, positions=item.positions_A)
            if item.isotopes is not None:
                atoms.set_array("isotope", np.asarray(item.isotopes, dtype=int))
            if item.formal_charges is not None:
                atoms.set_array("formal_charge", np.array([c or 0 for c in item.formal_charges]))
                atoms.set_array("formal_charge_known", np.array([c is not None for c in item.formal_charges]))
            template = MolecularTemplate(atoms, identifier=item.identifier, chemical_identity=item.chemical_identity,
                                         bonds=tuple(b.model_dump(exclude_none=True) for b in item.bonds),
                                         stereochemistry=tuple(item.stereochemistry or ()))
            origins[item.identifier] = [None] * len(atoms)
        templates[item.identifier] = template
    return templates, origins


def _report_number(value):
    """An unbounded distance-to-special site has no finite measurement."""
    if isinstance(value, dict):
        return {k: _report_number(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_report_number(v) for v in value]
    if isinstance(value, (float, np.floating)) and not math.isfinite(value):
        return None
    return value


def _setup(inputs, params):
    from molcrys_kit.operations import MolecularPose, analyze_molecular_pose

    context = _context(inputs, params)
    templates, origins = _templates(inputs, params)
    size = sum(templates[pose.template].atom_count for pose in params.poses)
    if size * len(context.operations) > MAX_SITES:
        raise ValueError(f"forward construction accepts at most {MAX_SITES} symmetry-expanded template sites")
    poses = []
    for item in params.poses:
        template = templates[item.template]
        if isinstance(item.anchor, int) and not 0 <= item.anchor < template.atom_count:
            raise ValueError("anchor index is outside its template")
        poses.append(MolecularPose(template, item.anchor_fractional, item.orientation, anchor=item.anchor,
                                   species=item.species, occupation=item.occupation))
    analyses = [_report_number(analyze_molecular_pose(context, pose).to_dict()) for pose in poses]
    return context, poses, origins, analyses


def _refused(exc, analyses=()):
    return Product({"refusal": {"type": type(exc).__name__, "message": str(exc)}, "pose_analyses": list(analyses)},
                   status="rejected")


def _pose_rotation(molecule, context, poses):
    pose = poses[molecule.info["forward_pose_index"]]
    operation = context.operations[molecule.info["forward_operation_index"]]
    return np.asarray(operation.cartesian_linear(context.lattice), dtype=float) @ np.asarray(
        pose.orientation, dtype=float
    )


def _orient_observables(molecules, context, poses):
    from ..effects.site_geometry import _rotate_laboratory_arrays

    for molecule in molecules:
        _rotate_laboratory_arrays(molecule, range(len(molecule)), _pose_rotation(molecule, context, poses))


def _ordered_product(inputs, crystal, origins, analyses, *, asu, context=None, poses=()):
    from molcrys_kit.io import write_forward_cif
    from .forward_preview import ordered_preview

    selected = crystal.metadata.get("selected_alternatives", {})
    representation = crystal.metadata["representation"]
    members = []
    source_ids = []
    by_molecule = [[] for _ in crystal.molecules]
    for site in crystal.get_site_records():
        by_molecule[site.molecule_index].append(str(site.site_id))
        template = crystal.molecules[site.molecule_index].info["forward_template_identifier"]
        source_ids.append(origins[template][site.local_index] if template in origins else None)
    for molecule, site_ids in zip(crystal.molecules, by_molecule):
        # MCK's forward writer stores the complete typed edge set. In 0.9.x
        # the corresponding NetworkX nodes may lack the element attribute its
        # own stoichiometry matcher reads. Supply the actual ASE identity at
        # the identical molecule-local index; no edge is added or perceived.
        graph = molecule.get_graph()
        for index, symbol in enumerate(molecule.get_chemical_symbols()):
            graph.nodes[index]["symbol"] = symbol
        members.append({"template": molecule.info["forward_template_identifier"], "site_ids": site_ids,
                        "pose_index": molecule.info["forward_pose_index"],
                        "operation_index": molecule.info["forward_operation_index"]})
    files = {"ordered/p1.cif": write_forward_cif(crystal, representation="p1").encode("utf-8")}
    if asu:
        files["ordered/asu.cif"] = write_forward_cif(crystal, representation="asu").encode("utf-8")
    warnings = []
    try:
        layers, png = ordered_preview(crystal, len(source_ids))
    except (ImportError, ValueError, KeyError, RuntimeError) as error:
        # The scientific crystal and native files remain selectable when an
        # optional renderer cannot generate the illustrative layer.
        layers, png = [], None
        warnings.append({"category": "ProjectionUnavailable", "message": str(error)})
    if png:
        files["ordered/mates.png"] = png
    realized = crystal.metadata["realized_symmetry"]
    data = {"representation": representation, "source_space_group": crystal.metadata["source_symmetry"]["space_group_number"],
            "realized_operations": realized["operation_count"], "realized_symmetry": realized,
            "site_count": len(source_ids), "pose_analyses": analyses, "members": members,
            "composition_accounting": _report_number(crystal.metadata["composition_accounting"]),
            "selected_alternatives": selected, "projection_member": "ordered/p1.cif",
            "asu_member": "ordered/asu.cif" if asu else None, "symmetry_layers": layers,
            "preview_image_member": "ordered/mates.png" if png else None}
    outcome = structure_outcome(crystal, inputs.snapshot, source_ids=source_ids,
                                provenance={"representation": representation, "selected_alternatives": selected})
    if context is not None and poses:
        from ..effects.lineage import attach_transforms

        sites = list(crystal.get_site_records())
        attach_transforms(
            outcome,
            inputs.snapshot,
            [_pose_rotation(crystal.molecules[site.molecule_index], context, poses) for site in sites],
        )
    return Product(data, [(representation.replace("_", " ").capitalize(), outcome)], files, warnings, status="constructed")


@attach_scientific_warnings
def construct_ordered(inputs: Inputs, params: Ordered) -> Product:
    from molcrys_kit.operations import construct_molecular_crystal

    analyses = []
    try:
        context, poses, origins, analyses = _setup(inputs, params)
        options = params.model_dump(include={"expected_formula", "formula_unit", "Z", "expected_charge", "reject_contacts"},
                                    exclude_none=True)
        crystal = construct_molecular_crystal(context, poses, **options)
        _orient_observables(crystal.molecules, context, poses)
        return _ordered_product(inputs, crystal, origins, analyses, asu=True, context=context, poses=poses)
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        return _refused(exc, analyses)


@attach_scientific_warnings
def construct_average(inputs: Inputs, params: Statistical) -> Product:
    from molcrys_kit.io import write_forward_cif
    from molcrys_kit.operations import construct_statistical_disorder
    from .forward_preview import average_preview

    analyses = []
    try:
        context, poses, _origins, analyses = _setup(inputs, params)
        options = params.model_dump(include={"expected_formula", "formula_unit", "Z", "expected_charge",
                                    "center_occupation", "center_occupancies", "correlation_status", "correlations"},
                                    exclude_none=True)
        model = construct_statistical_disorder(context, poses, **options)
        _orient_observables((alt.molecule for alt in model.alternatives if alt.molecule is not None), context, poses)
        files = {}
        with TemporaryDirectory() as folder:
            for form, companion in (("p1", "disorder.json"), ("asu", "asu.disorder.json")):
                path = Path(folder) / (form + ".cif")
                sidecar = Path(folder) / companion
                write_forward_cif(model, filename=str(path), representation=form, sidecar_path=str(sidecar))
                files["average/" + path.name] = path.read_bytes()
                files["average/" + companion] = sidecar.read_bytes()
        png = average_preview(model)
        if png:
            files["average/sites.png"] = png
        orbits = {}
        for alt in (*model.alternatives, *model.vacancies):
            orbits.setdefault(alt.orbit_id, []).append({
                "id": alt.alternative_id, "weight": alt.weight, "vacancy": alt.vacancy,
                "operation_index": alt.operation_index, "center_fractional": alt.center_fractional.tolist()})
        return Product({"representation": "statistical_average", "source_space_group": context.space_group_number,
                        "operations": len(context.operations), "expected_formula": model.expected_formula,
                        "pose_analyses": analyses, "orbits": orbits,
                        "average_sites": [{"symbol": s.symbol, "fractional": s.fractional.tolist(), "occupancy": s.occupancy,
                                           "orbit_id": s.orbit_id, "alternative_ids": list(s.alternative_ids)}
                                          for s in model.average_sites],
                        "constraints": dict(model.constraint_report), "projection_member": "average/p1.cif",
                        "sidecar_member": "average/disorder.json", "asu_member": "average/asu.cif",
                        "asu_sidecar_member": "average/asu.disorder.json",
                        "preview_image_member": "average/sites.png" if png else None},
                       files=files, status="constructed",
                       warnings=["Average site occupancies are marginals. The paired JSON preserves whole-molecule states and correlations."])
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        return _refused(exc, analyses)


@attach_scientific_warnings
def select_realization(inputs: Inputs, params: Realization) -> Product:
    from molcrys_kit.operations import read_statistical_disorder_companion, select_ordered_realization

    try:
        payload = json.loads(params.companion_text)
        if not isinstance(payload, dict) or not payload.get("cif_binding"):
            raise ValueError("a CIF-bound statistical companion is required")
        alternatives = payload.get("alternatives", [])
        if len(alternatives) > MAX_SITES:
            raise ValueError("statistical companion exceeds the alternative limit")
        model = read_statistical_disorder_companion(payload, cif_text=params.average_cif)
        if set(params.selections) != {alt.orbit_id for alt in (*model.alternatives, *model.vacancies)}:
            raise ValueError("choose an explicit alternative ID for every occupied or vacancy orbit")
        crystal = select_ordered_realization(model, params.selections, reject_contacts=params.reject_contacts)
        if not len(crystal.molecules):
            raise ValueError("an all-vacancy selection has no atomic structure to commit")
        # An imported companion has its own template genealogy; the launch
        # Scene's unrelated site IDs cannot be substituted for that ancestry.
        return _ordered_product(inputs, crystal, {}, [], asu=False)
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        return _refused(exc)


SPECS = (
    Capability("construct_molecular_crystal", "Construct ordered symmetry mates", "Structure", Ordered,
               construct_ordered, ("molcrys_kit.operations.construct_molecular_crystal", "molcrys_kit.io.write_forward_cif"),
               data_model=OrderedReport),
    Capability("construct_statistical_disorder", "Construct a statistical disorder model", "StatisticalDisorderModel",
               Statistical, construct_average, ("molcrys_kit.operations.construct_statistical_disorder",
                                                 "molcrys_kit.io.write_forward_cif"), data_model=AverageReport),
    Capability("select_ordered_realization", "Select an ordered realization from a companion", "Structure",
               Realization, select_realization, ("molcrys_kit.operations.select_ordered_realization",
                                                  "molcrys_kit.operations.read_statistical_disorder_companion"),
               data_model=OrderedReport, input_kind="StatisticalDisorderModel"),
)
