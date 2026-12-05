"""Describe the existing structural operations to all workbench clients."""

from __future__ import annotations

from functools import partial
import math
from typing import Annotated, Literal

from pydantic import Field

from ..effects.lineage import validate_lineage
from ..effects.operations import run_operation
from .contracts import Capability, Inputs, Parameters, Product


Vector = Annotated[list[float], Field(min_length=3, max_length=3)]
Image = Annotated[list[int], Field(min_length=3, max_length=3)]
Basis = Annotated[list[Vector], Field(min_length=3, max_length=3)]
Positive = Annotated[int, Field(ge=1)]
MAX_OUTPUT_SITES = 50_000


class Supercell(Parameters):
    a: Positive = 1
    b: Positive = 1
    c: Positive = 1


class DeleteCopy(Supercell):
    source_site_id: str
    image: Image
    allow_home_image: bool = False


class Slab(Parameters):
    miller: Image
    vacuum: float = Field(default=10.0, ge=0)
    layers: Positive | None = None
    min_thickness: float | None = Field(default=None, gt=0)


class Insert(Parameters):
    symbols: list[str] = Field(min_length=1, max_length=MAX_OUTPUT_SITES)
    positions: list[Vector] = Field(min_length=1, max_length=MAX_OUTPUT_SITES)
    origin: Vector = [0., 0., 0.]
    origin_system: Literal["cartesian", "fractional"] = "cartesian"
    rotation: Basis | None = None
    clash_policy: Literal["reject", "allow"] = "reject"
    clash_threshold: float = Field(default=1., gt=0)


class Sites(Parameters):
    sites: Annotated[list[str], Field(min_length=1)]


class Substitute(Sites):
    symbol: str


class Translate(Sites):
    vector: Vector


class Rotate(Sites):
    axis: Vector
    angle: float
    center: Literal["com", "centroid"] = "com"


class Torsion(Sites):
    angle: float
    moving_side: Literal["i", "j"] = "j"


class BondThreshold(Parameters):
    elements: Annotated[list[str], Field(min_length=2, max_length=2)]
    distance_A: float = Field(gt=0)


class Perception(Parameters):
    bond_scale: float = Field(default=1., gt=0)
    bond_thresholds: list[BondThreshold] = []


class Hydrogens(Parameters):
    target_elements: list[str] | None = None
    use_formula_moiety: bool = False


class Solvent(Parameters):
    targets: list[str] | None = None
    molecule_indices: list[int] | None = None


class SiteImage(Parameters):
    site_id: str
    image: Image = [0, 0, 0]


class Selection(Parameters):
    instances: list[SiteImage] = Field(min_length=1, max_length=MAX_OUTPUT_SITES)
    pbc: bool | list[bool] = False
    cell: Basis | None = None
    equivalences: list[list[SiteImage]] | None = None


class EditReport(Parameters):
    n_sites: int
    mapping: list[dict]
    diagnostics: list[str]


def _preview(command: str, sources: Inputs, params: Parameters) -> Product:
    count = sources.snapshot.n_sites
    if isinstance(params, Supercell):
        count *= params.a * params.b * params.c
    elif isinstance(params, Slab):
        layers = params.layers or 1
        if params.min_thickness is not None:
            from molcrys_kit.operations import get_surface_basis
            from molcrys_kit.utils.geometry import orient_lattice

            lattice = sources.crystal.lattice
            basis = get_surface_basis(*params.miller, lattice)
            oriented, _ = orient_lattice(basis.T @ lattice, target_axis=2)
            layers = max(layers, math.ceil(params.min_thickness / abs(oriented[2, 2])))
        count *= layers
    elif isinstance(params, Insert):
        count += len(params.symbols)
    if count > MAX_OUTPUT_SITES:
        raise ValueError(f"interactive {command} supports up to {MAX_OUTPUT_SITES:,} sites")
    outcome = run_operation(command, sources.crystal, params.model_dump(exclude_none=True))
    ancestry = validate_lineage(outcome, sources.snapshot)
    return Product({"n_sites": len(ancestry.edges), "mapping": ancestry.mappings,
                    "diagnostics": outcome.diagnostics}, [(command, outcome)], status="constructed")


SPECS = tuple(
    Capability(command, title, "Structure", params, partial(_preview, command), data_model=EditReport)
    for command, title, params in (
        ("build_supercell", "Build a supercell", Supercell),
        ("delete_periodic_copy", "Delete a periodic copy", DeleteCopy),
        ("build_slab", "Build a slab", Slab),
        ("insert_molecule", "Insert a molecule", Insert),
        ("delete_sites", "Delete selected sites", Sites),
        ("replace_species", "Replace selected species", Substitute),
        ("translate_atom", "Translate selected atoms", Translate),
        ("translate_molecule", "Translate a molecule", Translate),
        ("rotate_molecule", "Rotate a molecule", Rotate),
        ("rotate_fragment", "Rotate a bond fragment", Torsion),
        ("reperceive_bonds", "Recalculate bond perception", Perception),
        ("add_hydrogens", "Add hydrogens", Hydrogens),
        ("remove_solvent", "Remove solvent", Solvent),
        ("materialize_selection", "Materialize selected site images", Selection),
    )
)
