"""Scientific operation adapters.

Each function consumes a private crystal copy and returns a new crystal
plus an output-to-source site mapping. None of them commit or touch a view.
Chemistry that MolCrysKit already publishes is called directly.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from molcrys_kit.constants.config import KEY_ASSEMBLY, KEY_ATOM_ID, KEY_DISORDER_GROUP

from .errors import (
    AmbiguousSelection,
    ClashError,
    UnsupportedOperation,
    ValidationError,
)
from .lineage import SiteLineage
from .refs import parse_image


@dataclass
class Outcome:
    crystal: Any
    # Older records and MCK operation adapters supply positional mappings.
    # The effect boundary verifies them against the input before use.
    index_map: list[int | None] | None = None
    mappings: list[dict[str, Any]] | None = None
    diagnostics: list[str] = field(default_factory=list)
    invalid_structure_fields: set[str] = field(default_factory=lambda: {"energy", "stress"})
    status: str = "ok"
    provenance: dict[str, Any] = field(default_factory=dict)
    # The canonical contract binds one source and Cartesian transform per output.
    lineage: tuple[SiteLineage, ...] | None = None
    site_orientations: dict[int, tuple[tuple[float, float, float], ...]] = field(default_factory=dict)

    def __post_init__(self):
        # Native adapters expose legacy positional results to direct callers.
        # Their mapping rows carry the source indices that generated those views.
        if self.index_map is None and self.mappings is not None and all(
            isinstance(row, Mapping) and "source_global_index" in row for row in self.mappings
        ):
            self.index_map = [row["source_global_index"] for row in self.mappings]

    @classmethod
    def from_record(cls, crystal, record):
        """Decode both per-output lineage and legacy positional metadata."""
        fields = dict(record)
        # Early v1 archives emitted an empty lineage alongside positional maps.
        if fields.get("lineage") == [] and "mappings" in fields:
            fields.pop("lineage")
        if "lineage" in fields:
            fields["lineage"] = tuple(SiteLineage.from_dict(item) for item in fields["lineage"])
        return cls(crystal=crystal, **fields)


def run_operation(command: str, crystal, params: Mapping[str, Any] | None) -> Outcome:
    params = dict(params or {})
    if command == "build_supercell":
        return build_supercell(crystal, params)
    if command == "build_slab":
        return build_slab(crystal, params)
    if command == "insert_molecule":
        return insert_molecule(crystal, params)
    if command == "delete_sites":
        return delete_sites(crystal, params)
    if command == "replace_species":
        return replace_species(crystal, params)
    if command in {"translate_atom", "translate_molecule", "rotate_molecule", "rotate_fragment"}:
        return transform_coordinates(command, crystal, params)
    if command == "reperceive_bonds":
        return reperceive_bonds(crystal, params)
    if command == "add_hydrogens":
        return add_hydrogens_op(crystal, params)
    if command == "remove_solvent":
        return remove_solvent(crystal, params)
    if command == "materialize_selection":
        return materialize_selection(crystal, params)
    if command == "commit_disorder_candidate":
        return commit_disorder_candidate(crystal, params)
    if command == "delete_periodic_copy":
        return delete_periodic_copy(crystal, params)
    raise UnsupportedOperation(
        f"unknown structural command {command!r}",
        hint="Display repetition stays on /api/v2/state supercell and /transforms.",
    )


IMPLEMENTED_COMMANDS = (
    "build_supercell",
    "build_slab",
    "insert_molecule",
    "delete_sites",
    "replace_species",
    "translate_atom",
    "translate_molecule",
    "rotate_molecule",
    "rotate_fragment",
    "reperceive_bonds",
    "add_hydrogens",
    "remove_solvent",
    "materialize_selection",
    "commit_disorder_candidate",
)


def build_supercell(crystal, params: Mapping[str, Any]) -> Outcome:
    from molcrys_kit.operations import create_supercell

    scaling = _strict_scaling(params, pbc=tuple(bool(value) for value in crystal.pbc))
    source_copy = crystal.copy()
    tag = "atomaestro.source_global_index"
    while any(tag in molecule.arrays for molecule in source_copy.molecules):
        tag += "_"
    for molecule in source_copy.molecules:
        molecule.set_array(tag, np.full(len(molecule), -1, dtype=int))
    for site in crystal.get_site_records():
        source_copy.molecules[site.molecule_index].arrays[tag][site.local_index] = site.global_index
    result = create_supercell(source_copy, scaling)
    mappings = _supercell_mapping(crystal, result, scaling, tag)
    for molecule in result.molecules:
        molecule.set_array(tag, None)
    from ..mck_compat.supercell_bonds import preserve_supercell_bonds

    preserve_supercell_bonds(crystal, result, scaling, mappings)
    return Outcome(
        crystal=result,
        mappings=mappings,
        provenance={"command": "build_supercell", "scaling": list(scaling)},
        diagnostics=[
            f"supercell {scaling[0]}x{scaling[1]}x{scaling[2]}",
        ],
    )


def build_slab(crystal, params: Mapping[str, Any]) -> Outcome:
    from molcrys_kit.operations import generate_topological_slab

    miller = _miller(params.get("miller"))
    layers = params.get("layers")
    vacuum = params.get("vacuum", 10.0)
    min_thickness = params.get("min_thickness")
    if layers is None and min_thickness is None:
        layers = 1
    if layers is not None:
        layers = _positive_int(layers, label="layers")
    try:
        vacuum_value = float(vacuum)
    except (TypeError, ValueError) as exc:
        raise ValidationError("vacuum must be a number") from exc
    if vacuum_value < 0:
        raise ValidationError("vacuum must be non-negative")
    kwargs = {"vacuum": vacuum_value}
    if layers is not None:
        kwargs["layers"] = layers
    if min_thickness is not None:
        kwargs["min_thickness"] = float(min_thickness)
    result = generate_topological_slab(crystal.copy(), miller, **kwargs)
    mappings = _match_ids(crystal, result, command="build_slab")
    parameters = result.get_lattice_parameters()
    return Outcome(
        crystal=result,
        mappings=mappings,
        provenance={
            "command": "build_slab",
            "miller": list(miller),
            "layers": layers,
            "vacuum": vacuum_value,
            "pbc": [bool(value) for value in result.pbc],
            "lattice_parameters": [float(value) for value in parameters],
        },
        diagnostics=["slab candidate is not a bulk-source edit"],
    )


def insert_molecule(crystal, params: Mapping[str, Any]) -> Outcome:
    from ..structure.snapshot import crystal_from_molecules, molecule_from_spec

    symbols = [str(symbol) for symbol in params.get("symbols") or []]
    positions = params.get("positions")
    if not symbols or positions is None:
        raise ValidationError("insert_molecule requires symbols and positions")
    rotation = _rotation(params.get("rotation"))
    origin = np.asarray(params.get("origin", (0.0, 0.0, 0.0)), dtype=float).reshape(3)
    system = str(params.get("origin_system") or "cartesian")
    if system == "fractional":
        origin = origin @ np.asarray(crystal.lattice, dtype=float)
    elif system != "cartesian":
        raise ValidationError("origin_system must be cartesian or fractional")
    local = np.asarray(positions, dtype=float)
    if local.shape != (len(symbols), 3):
        raise ValidationError("positions must have shape (N, 3)")
    placed = (rotation @ local.T).T + origin
    clash_policy = str(params.get("clash_policy") or "reject")
    if clash_policy not in {"reject", "allow"}:
        raise ValidationError("clash_policy must be reject or allow")
    threshold = float(params.get("clash_threshold", 1.0))
    if threshold <= 0:
        raise ValidationError("clash_threshold must be positive")
    distance = _nearest_host_distance(crystal, placed)
    if clash_policy == "reject" and distance < threshold:
        raise ClashError(
            f"insertion clashes at {distance:.4f} Å (threshold {threshold:.4f} Å); no optimization was attempted"
        )
    molecule = molecule_from_spec(
        symbols,
        placed,
        lattice=crystal.lattice,
        pbc=tuple(bool(value) for value in crystal.pbc),
    )
    molecules = [item.copy() for item in crystal.molecules]
    molecules.append(molecule)
    result = crystal_from_molecules(
        crystal.lattice,
        molecules,
        pbc=tuple(bool(value) for value in crystal.pbc),
        metadata=dict(crystal.metadata),
    )
    mappings = _match_ids(crystal, result, command="insert_molecule")
    return Outcome(
        crystal=result,
        mappings=mappings,
        provenance={
            "command": "insert_molecule",
            "origin_system": system,
            "clash_policy": clash_policy,
            "clash_threshold": threshold,
            "minimum_host_distance": distance,
            "rotation": rotation.tolist(),
        },
        diagnostics=[] if distance >= threshold else [f"clash allowed at {distance:.4f} Å"],
    )


def delete_sites(crystal, params: Mapping[str, Any]) -> Outcome:
    from ..structure.snapshot import crystal_from_molecules, molecule_without_locals
    from collections import defaultdict

    targets = _explicit_source_sites(params)
    by_molecule: dict[int, set[int]] = {}
    records = {str(record.site_id): record for record in crystal.get_site_records()}
    missing = sorted(set(targets) - set(records))
    if missing:
        raise ValidationError("unknown site ids: " + ", ".join(missing))
    for site_id in targets:
        record = records[site_id]
        by_molecule.setdefault(int(record.molecule_index), set()).add(int(record.local_index))
    old_bonds = crystal.get_bond_records()
    molecules = []
    for index, molecule in enumerate(crystal.molecules):
        if index not in by_molecule:
            kept = molecule.copy()
        else:
            kept = molecule_without_locals(molecule, by_molecule[index])
        if kept is not None:
            # Stored endpoints are global indices in the pre-edit crystal.
            # Remove stale records before MCK validates the new site partition.
            for key in ("atom_indices", "bond_records", "bond_pairs"):
                kept.info.pop(key, None)
            molecules.append(kept)
    if not molecules:
        raise ValidationError("delete_sites would remove every atom")
    result = crystal_from_molecules(
        crystal.lattice,
        molecules,
        pbc=tuple(bool(value) for value in crystal.pbc),
        metadata=dict(crystal.metadata),
    )
    mappings = _match_ids(crystal, result, command="delete_sites")
    remap = {row["source_global_index"]: row["output_global_index"] for row in mappings}
    owners = {site.global_index: site.molecule_index for site in result.get_site_records()}
    surviving = defaultdict(list)
    for bond in old_bonds:
        left = remap.get(bond.left_global_index)
        right = remap.get(bond.right_global_index)
        if left is None or right is None:
            continue
        surviving[owners[left]].append({
            "left": left, "right": right, "role": bond.role,
            "vector": list(bond.vector_A),
            "right_image_shift": list(bond.right_image_shift),
        })
    for i, molecule in enumerate(result.molecules):
        if surviving[i]:
            molecule.info["bond_records"] = surviving[i]
    return Outcome(
        crystal=result,
        mappings=mappings,
        provenance={"command": "delete_sites", "site_ids": sorted(targets)},
    )


def replace_species(crystal, params: Mapping[str, Any]) -> Outcome:
    from ..structure.snapshot import crystal_from_molecules, replace_symbols

    symbol = str(params.get("symbol") or "").strip()
    if not symbol:
        raise ValidationError("replace_species requires symbol")
    _known_element(symbol)
    targets = _explicit_source_sites(params)
    records = {str(record.site_id): record for record in crystal.get_site_records()}
    missing = sorted(set(targets) - set(records))
    if missing:
        raise ValidationError("unknown site ids: " + ", ".join(missing))
    by_molecule: dict[int, dict[int, str]] = {}
    for site_id in targets:
        record = records[site_id]
        by_molecule.setdefault(int(record.molecule_index), {})[int(record.local_index)] = symbol
    molecules = []
    for index, molecule in enumerate(crystal.molecules):
        if index in by_molecule:
            molecules.append(replace_symbols(molecule, by_molecule[index]))
        else:
            molecules.append(molecule.copy())
    result = crystal_from_molecules(
        crystal.lattice,
        molecules,
        pbc=tuple(bool(value) for value in crystal.pbc),
        metadata=dict(crystal.metadata),
    )
    mappings = _match_ids(crystal, result, command="replace_species")
    return Outcome(
        crystal=result,
        mappings=mappings,
        provenance={"command": "replace_species", "symbol": symbol, "site_ids": sorted(targets)},
    )


def transform_coordinates(command: str, crystal, params: Mapping[str, Any]) -> Outcome:
    """Apply a source-site geometry edit through MolCrysKit's public operations.

    MolCrysKit rotates Cartesian positions and leaves laboratory-frame arrays
    such as ``u_cart`` in the input orientation. The geometry helper applies
    that same rotation and records it for session properties.
    """
    from .site_geometry import coordinate_edit

    result, details, orientations = coordinate_edit(
        command,
        crystal,
        params,
        explicit_sites=_explicit_source_sites,
    )
    mappings = _match_ids(crystal, result, command=command)
    return Outcome(
        crystal=result,
        mappings=mappings,
        provenance={"command": command, **details},
        diagnostics=[
            "Geometric edit retains the input bond graph; no energy optimization was performed."
        ],
        site_orientations=orientations,
    )


def reperceive_bonds(crystal, params: Mapping[str, Any]) -> Outcome:
    """Build a revision-local bond graph without modifying global user config.

    Source site identities are preserved. Image shifts are rebased onto the
    unwrapped coordinates, and stored fractional-coordinate arrays that still
    describe the previous image are dropped.
    """
    from molcrys_kit.structures.crystal import MolecularCrystal
    from .site_geometry import STALE_REPERCEPTION_KEYS, rebase_unwrapped_image_shifts

    try:
        scale = float(params.get("bond_scale", 1.0))
    except (TypeError, ValueError) as exc:
        raise ValidationError("bond_scale must be a positive finite number") from exc
    if not np.isfinite(scale) or scale <= 0:
        raise ValidationError("bond_scale must be a positive finite number")
    pairs = params.get("bond_thresholds") or []
    if not isinstance(pairs, list):
        raise ValidationError("bond_thresholds must be a list of element pairs")
    thresholds = {}
    for item in pairs:
        if not isinstance(item, Mapping) or not isinstance(item.get("elements"), (list, tuple)) or len(item["elements"]) != 2:
            raise ValidationError("each bond threshold needs two elements")
        first, second = (str(value) for value in item["elements"])
        _known_element(first)
        _known_element(second)
        try:
            distance = float(item["distance_A"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValidationError("bond threshold must be a positive finite distance") from exc
        if not np.isfinite(distance) or distance <= 0:
            raise ValidationError("bond threshold must be a positive finite distance")
        thresholds[(first, second)] = distance
    result = MolecularCrystal.from_ase(crystal.to_ase(), bond_scale=scale, bond_thresholds=thresholds or None)
    result.metadata = copy.deepcopy(crystal.metadata)
    result.formula_moiety = crystal.formula_moiety
    result.disorder_provenance = copy.deepcopy(crystal.disorder_provenance)
    mappings = _match_ids(crystal, result, command="reperceive_bonds")
    index_map = [row["source_global_index"] for row in mappings]
    if any(index is None for index in index_map) or len(index_map) != len(crystal.get_site_records()):
        raise ValidationError("bond perception could not preserve source site identities")
    result.extra_arrays = {
        key: np.asarray(value)[np.asarray(index_map, dtype=int)].copy()
        for key, value in crystal.extra_arrays.items()
        if key not in STALE_REPERCEPTION_KEYS
    }
    rebase_unwrapped_image_shifts(crystal, result)
    return Outcome(
        crystal=result, mappings=mappings,
        provenance={"command": "reperceive_bonds", "bond_scale": scale, "bond_thresholds": list(pairs)},
        diagnostics=["Bond perception may change molecular grouping; review the candidate before committing."],
    )


def add_hydrogens_op(crystal, params: Mapping[str, Any]) -> Outcome:
    from molcrys_kit.operations import add_hydrogens

    if params.get("optimize_torsion"):
        raise UnsupportedOperation("add_hydrogens does not run torsion or energy optimization")
    elements = params.get("target_elements")
    if elements is not None:
        elements = [str(item) for item in elements]
    result = add_hydrogens(
        crystal.copy(),
        target_elements=elements,
        optimize_torsion=False,
        use_formula_moiety=bool(params.get("use_formula_moiety", False)),
    )
    if sum(len(molecule) for molecule in result.molecules) == sum(len(molecule) for molecule in crystal.molecules):
        raise ValidationError("add_hydrogens did not insert any hydrogen atoms")
    mappings = _match_ids(crystal, result, command="add_hydrogens")
    return Outcome(
        crystal=result,
        mappings=mappings,
        provenance={"command": "add_hydrogens", "target_elements": elements},
    )


def remove_solvent(crystal, params: Mapping[str, Any]) -> Outcome:
    from molcrys_kit.operations import remove_solvents

    targets = params.get("targets")
    indices = params.get("molecule_indices")
    if targets and indices:
        raise ValidationError("remove_solvent accepts formulas or molecule indices, not both")
    if indices is not None:
        return _remove_molecule_indices(crystal, indices)
    if not isinstance(targets, (list, tuple)) or not targets:
        raise ValidationError("remove_solvent requires explicit formula targets or molecule_indices")
    formulas = [str(item) for item in targets]
    before = _formulas(crystal)
    result = remove_solvents(crystal.copy(), formulas)
    after = _formulas(result)
    if before == after:
        raise ValidationError("no molecule matched the explicit solvent targets: " + ", ".join(formulas))
    mappings = _match_ids(crystal, result, command="remove_solvent")
    return Outcome(
        crystal=result,
        mappings=mappings,
        provenance={"command": "remove_solvent", "targets": formulas},
    )


def materialize_selection(crystal, params: Mapping[str, Any]) -> Outcome:
    if params.get("bake_display_transforms"):
        raise UnsupportedOperation("materialize_selection does not bake display-object transforms")
    instances = params.get("instances")
    if not isinstance(instances, (list, tuple)) or not instances:
        raise ValidationError("materialize_selection requires explicit instances")
    pbc_flags = _materialize_pbc(params.get("pbc", False))
    records = {str(record.site_id): record for record in crystal.get_site_records()}
    symbols = []
    positions = []
    occupancies = []
    labels = []
    disorder_groups = []
    assemblies = []
    mappings = []
    for instance in instances:
        if not isinstance(instance, Mapping):
            raise AmbiguousSelection("each instance must name a source site_id and image")
        ghost = instance.get("kind") in {"ghost", "annotation"} or instance.get("provenance") in {"none", "rendered"}
        if ghost and not instance.get("site_id"):
            raise AmbiguousSelection("provenance-free ghosts and annotations are not scientific atoms")
        if "display_index" in instance and "site_id" not in instance:
            raise AmbiguousSelection("a display index is not a scientific site")
        site_id = str(instance.get("site_id") or "")
        if site_id not in records:
            raise AmbiguousSelection(f"instance {site_id!r} is not a source site of this revision")
        image = parse_image(instance.get("image"))
        record = records[site_id]
        cartesian = np.asarray(record.cartesian_position_A, dtype=float) + np.asarray(image, dtype=float) @ np.asarray(crystal.lattice, dtype=float)
        symbols.append(str(record.symbol))
        positions.append(cartesian)
        occupancies.append(float(record.occupancy))
        labels.append(str(record.label))
        disorder_groups.append(int(record.disorder_group or 0))
        assembly = record.disorder_assembly
        assemblies.append("" if assembly in (None, ".", "") else str(assembly))
        mappings.append(
            {
                "source_site_id": site_id,
                "source_global_index": int(record.global_index),
                "image": list(image),
                "output_site_id": f"cluster:{len(symbols) - 1}",
            }
        )
    if any(pbc_flags):
        return _materialize_periodic_cell(
            params,
            symbols=symbols,
            positions=positions,
            occupancies=occupancies,
            labels=labels,
            disorder_groups=disorder_groups,
            assemblies=assemblies,
            mappings=mappings,
            pbc_flags=pbc_flags,
        )
    if "cell" in params or "equivalences" in params:
        raise ValidationError("cell and equivalences require periodic pbc")
    center = np.mean(np.asarray(positions, dtype=float), axis=0)
    span = np.ptp(np.asarray(positions, dtype=float), axis=0)
    length = float(max(10.0, np.max(span) + 8.0))
    lattice = np.eye(3) * length
    shifted = np.asarray(positions, dtype=float) - center + np.array([length, length, length]) / 2.0
    return _materialize_cluster(
        symbols,
        shifted,
        occupancies,
        labels,
        disorder_groups,
        assemblies,
        mappings,
        lattice=lattice,
        pbc_flags=(False, False, False),
        metadata={"materialized": "finite-cluster"},
        diagnostics=["finite cluster uses PBC=False and does not infer a cell from the view"],
    )


def commit_disorder_candidate(crystal, params: Mapping[str, Any]) -> Outcome:
    retained = params.get("crystal")
    if retained is None:
        from molcrys_kit.analysis.disorder.process import (
            generate_ordered_replicas_from_disordered_sites,
        )

        from ..mck_compat.disorder_resolver import DISORDER_RESOLVER_LOCK, refuse_incomplete
        from ..mck_compat.registry import require_supported_molcryskit

        # Regenerating a candidate runs the solver, so it takes the same gate.
        require_supported_molcryskit()
        method = str(params.get("method") or "enumerate")
        if method not in {"optimal", "enumerate", "random"}:
            raise ValidationError("disorder method must be optimal, enumerate, or random")
        if "count" in params and params.get("count") is not None:
            count = _positive_int(params.get("count"), label="count")
        else:
            count = 1
        seed = params.get("seed")
        seed = None if seed in (None, "") else int(seed)
        if method == "random" and seed is None:
            raise ValidationError("unseeded random disorder generation cannot be committed reproducibly; store the candidate first")
        with DISORDER_RESOLVER_LOCK:
            replicas = generate_ordered_replicas_from_disordered_sites(
                crystal=crystal.copy(), generate_count=count, method=method,
                random_seed=seed, return_kept_indices=True,
            )
        if not replicas:
            raise ValidationError("disorder generation produced no scientific candidate")
        index = int(params.get("candidate_index") or 0)
        if not 0 <= index < len(replicas):
            raise ValidationError(f"candidate_index {index} is outside the generated set")
        retained, kept = replicas[index]
        refuse_incomplete(retained, ValidationError)
        retained = retained.copy()
        kept_indices = [int(item) for item in kept]
    else:
        retained = retained.copy()
        kept_indices = [int(item) for item in params.get("kept_indices") or []]
    mappings = _match_ids(crystal, retained, command="commit_disorder_candidate")
    return Outcome(
        crystal=retained,
        mappings=mappings,
        provenance={
            "command": "commit_disorder_candidate",
            "kept_indices": kept_indices,
            "method": params.get("method"),
            "seed": params.get("seed"),
            "candidate_index": params.get("candidate_index", 0),
            **{key: params[key] for key in (
                "count", "coupled", "independent_assemblies", "realization_id",
                "kept_site_ids", "input_fingerprint", "source_sha256",
                "molcryskit_version", "generation_warnings",
            ) if key in params},
        },
        diagnostics=["committed the scientific disorder candidate, not highlight indices"],
    )


def delete_periodic_copy(crystal, params: Mapping[str, Any]) -> Outcome:
    """Build a real supercell and delete one mapped image in the same result."""

    scaling = _strict_scaling({"a": params.get("a"), "b": params.get("b"), "c": params.get("c"), **params}, pbc=tuple(bool(value) for value in crystal.pbc))
    site_id = str(params.get("source_site_id") or "")
    if not site_id:
        raise AmbiguousSelection("delete_periodic_copy requires source_site_id")
    image = parse_image(params.get("image"))
    if image == (0, 0, 0) and not params.get("allow_home_image"):
        raise AmbiguousSelection(
            "deleting the home image of a display repeat is a source-site edit; "
            "pass the periodic image explicitly or call delete_sites"
        )
    staged = build_supercell(crystal, {"a": scaling[0], "b": scaling[1], "c": scaling[2]})
    match = next(
        (
            item
            for item in staged.mappings
            if item["source_site_id"] == site_id and tuple(item["image"]) == image
        ),
        None,
    )
    if match is None:
        raise ValidationError(f"no supercell site matches {site_id} at image {image}")
    deleted = delete_sites(staged.crystal, {"sites": [{"site_id": match["output_site_id"]}]})
    # The deletion indexes the intermediate supercell. Compose its retained
    # sites with the supercell mapping back to the original input revision.
    parent_by_copy = {row["output_site_id"]: row for row in staged.mappings}
    mappings = [
        {**parent_by_copy[row["source_site_id"]], "output_site_id": row["output_site_id"],
         "output_global_index": row["output_global_index"], "command": "delete_periodic_copy"}
        for row in deleted.mappings
    ]
    return Outcome(
        crystal=deleted.crystal,
        mappings=mappings,
        provenance={
            "command": "delete_periodic_copy",
            "scaling": list(scaling),
            "source_site_id": site_id,
            "image": list(image),
            "deleted_site_id": match["output_site_id"],
            "steps": ["build_supercell", "delete_sites"],
        },
        diagnostics=["single transaction; the source revision is not partially expanded"],
    )


def _strict_scaling(params: Mapping[str, Any], *, pbc: tuple[bool, bool, bool]) -> tuple[int, int, int]:
    if params.get("matrix") is not None:
        matrix = np.asarray(params["matrix"], dtype=float)
        if matrix.shape != (3, 3) or not np.all(np.isfinite(matrix)):
            raise ValidationError("supercell matrix must be a finite 3x3")
        if not np.allclose(matrix, np.diag(np.diag(matrix))):
            raise UnsupportedOperation(
                "nondiagonal supercell matrices are not supported and are not replaced by their diagonal"
            )
        raw_values = [(matrix[index, index], True) for index in range(3)]
    else:
        missing = [axis for axis in "abc" if axis not in params]
        if missing:
            raise ValidationError("build_supercell requires positive integer a, b, and c")
        raw_values = [(params[axis], False) for axis in "abc"]
    cleaned = []
    for axis, (raw, from_matrix), periodic in zip("abc", raw_values, pbc):
        if from_matrix:
            if isinstance(raw, bool) or not float(raw).is_integer():
                raise ValidationError(f"repetition along {axis} must be a positive integer, not {raw!r}")
        elif not _is_strict_int(raw):
            raise ValidationError(f"repetition along {axis} must be a positive integer, not {raw!r}")
        number = int(raw)
        if number < 1:
            raise ValidationError(f"repetition along {axis} must be a positive integer")
        if not periodic and number != 1:
            raise ValidationError(f"cannot repeat a nonperiodic direction {axis}")
        cleaned.append(number)
    return tuple(cleaned)  # type: ignore[return-value]


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, (int, np.integer)) and not isinstance(value, bool)


def _positive_int(value: Any, *, label: str) -> int:
    if not _is_strict_int(value) or int(value) < 1:
        raise ValidationError(f"{label} must be a positive integer")
    return int(value)


def _miller(value: Any) -> tuple[int, int, int]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValidationError("miller must be three integers")
    try:
        miller = tuple(int(item) for item in value)
    except (TypeError, ValueError) as exc:
        raise ValidationError("miller must be three integers") from exc
    if miller == (0, 0, 0):
        raise ValidationError("miller indices cannot all be zero")
    return miller  # type: ignore[return-value]


def _rotation(value: Any) -> np.ndarray:
    if value is None:
        return np.eye(3)
    matrix = np.asarray(value, dtype=float)
    if matrix.shape != (3, 3) or not np.all(np.isfinite(matrix)):
        raise ValidationError("rotation must be a finite 3x3 matrix")
    if abs(float(np.linalg.det(matrix)) - 1.0) > 1e-6 or not np.allclose(matrix.T @ matrix, np.eye(3), atol=1e-6):
        raise ValidationError("rotation must be a proper orthogonal matrix")
    return matrix


def _known_element(symbol: str) -> None:
    from ase.data import chemical_symbols

    if symbol not in set(chemical_symbols[1:]):
        raise ValidationError(f"unknown element symbol: {symbol}")


def _explicit_source_sites(params: Mapping[str, Any]) -> set[str]:
    sites = params.get("sites")
    if isinstance(sites, (str, bytes)) or not isinstance(sites, (list, tuple)) or not sites:
        raise ValidationError("sites must be a non-empty list of source site references")
    found = set()
    for site in sites:
        if isinstance(site, str):
            found.add(site)
            continue
        if not isinstance(site, Mapping):
            raise AmbiguousSelection("site references must be objects with site_id")
        if "display_index" in site and "site_id" not in site:
            raise AmbiguousSelection("a display index is not a source site; materialize the supercell first")
        image = parse_image(site.get("image"))
        if image != (0, 0, 0):
            raise AmbiguousSelection(
                "a periodic image is not a source site; build_supercell and delete the mapped site, "
                "or call delete_periodic_copy as one transaction"
            )
        site_id = str(site.get("site_id") or "")
        if not site_id:
            raise AmbiguousSelection("structural edits require an explicit site_id")
        found.add(site_id)
    return found


def _ids(molecule) -> list[str]:
    return [str(value) for value in molecule.arrays[KEY_ATOM_ID]]


def _source_index(crystal) -> dict[str, int]:
    return {str(record.site_id): int(record.global_index) for record in crystal.get_site_records()}


def _match_ids(source, result, *, command: str) -> list[dict[str, Any]]:
    source_index = _source_index(source)
    mappings = []
    for record in result.get_site_records():
        site_id = str(record.site_id)
        source_site = site_id if site_id in source_index else site_id.split("~", 1)[0]
        source_global = source_index.get(source_site)
        mappings.append(
            {
                "source_site_id": source_site if source_global is not None else None,
                "source_global_index": source_global,
                "output_site_id": site_id,
                "output_global_index": int(record.global_index),
                "command": command,
            }
        )
    return mappings


def _supercell_mapping(source, result, scaling: tuple[int, int, int], tag: str):
    from ..structure.connectivity import integer_image

    # MCK 0.10 joins replicas along periodic bonds. Per-site identity survives
    # that regrouping; molecule count and order no longer identify an image.
    parents = {site.global_index: site for site in source.get_site_records()}
    inverse = np.linalg.inv(source.lattice)
    seen = set()
    mappings = []
    for site in result.get_site_records():
        atoms = result.molecules[site.molecule_index]
        if tag not in atoms.arrays:
            raise ValidationError("supercell lost source site identities")
        parent = parents.get(int(atoms.arrays[tag][site.local_index]))
        if parent is None:
            raise ValidationError("supercell returned an unknown source site identity")
        delta = np.asarray(site.cartesian_position_A) - np.asarray(parent.cartesian_position_A)
        image = tuple(int(v) for v in integer_image(delta @ inverse, what="supercell source image"))
        key = (parent.global_index, image)
        if key in seen or not all(0 <= axis < count for axis, count in zip(image, scaling)):
            raise ValidationError("supercell returned an invalid or duplicate source image")
        seen.add(key)
        mappings.append({
            "source_site_id": str(parent.site_id),
            "source_global_index": int(parent.global_index),
            "output_site_id": str(site.site_id),
            "output_global_index": int(site.global_index),
            "image": list(image),
            "command": "build_supercell",
        })
    if len(seen) != len(parents) * int(np.prod(scaling)):
        raise ValidationError("supercell mapping did not cover all source images")
    return mappings


def _materialize_pbc(value) -> tuple[bool, bool, bool]:
    if value in (False, None):
        return (False, False, False)
    if value is True:
        return (True, True, True)
    if isinstance(value, (list, tuple)) and len(value) == 3:
        return tuple(bool(item) for item in value)
    raise ValidationError("pbc must be false, true, or three boolean flags")


def _materialize_periodic_cell(
    params,
    *,
    symbols,
    positions,
    occupancies,
    labels,
    disorder_groups,
    assemblies,
    mappings,
    pbc_flags,
) -> Outcome:
    if "cell" not in params or "equivalences" not in params:
        raise UnsupportedOperation(
            "periodic materialization requires an explicit cell and equivalence relations"
        )
    lattice = np.asarray(params["cell"], dtype=float)
    if lattice.shape != (3, 3) or abs(float(np.linalg.det(lattice))) < 1e-8:
        raise ValidationError("periodic materialization cell must be an invertible 3x3 matrix")
    groups, grouped = _equivalence_groups(params["equivalences"], mappings)
    inverse = np.linalg.inv(lattice)
    fractionals = []
    for cartesian in positions:
        fractional = np.asarray(cartesian, dtype=float) @ inverse
        for axis, flag in enumerate(pbc_flags):
            if flag:
                fractional[axis] %= 1.0
        fractionals.append(fractional)
    kept = []
    for group in groups:
        anchor = fractionals[group[0]]
        for other in group[1:]:
            if not _same_wrapped_fractional(anchor, fractionals[other], pbc_flags):
                raise ValidationError("equivalence group does not land on one periodic site")
        kept.append(group[0])
    for index, fractional in enumerate(fractionals):
        if index in grouped:
            continue
        if any(_same_wrapped_fractional(fractional, fractionals[earlier], pbc_flags) for earlier in kept):
            raise ValidationError("periodic images coincide but were not declared equivalent")
        kept.append(index)
    selected_symbols = [symbols[index] for index in kept]
    selected_positions = [fractionals[index] @ lattice for index in kept]
    selected_mappings = [mappings[index] for index in kept]
    return _materialize_cluster(
        selected_symbols,
        selected_positions,
        [occupancies[index] for index in kept],
        [labels[index] for index in kept],
        [disorder_groups[index] for index in kept],
        [assemblies[index] for index in kept],
        selected_mappings,
        lattice=lattice,
        pbc_flags=pbc_flags,
        metadata={"materialized": "periodic-cell"},
        diagnostics=["periodic materialization uses the supplied cell and equivalence groups"],
    )


def _equivalence_groups(payload, mappings):
    if not isinstance(payload, list):
        raise ValidationError("equivalences must be a list of instance groups")
    index = {
        (str(item["source_site_id"]), tuple(int(value) for value in item["image"])): position
        for position, item in enumerate(mappings)
    }
    groups = []
    grouped: set[int] = set()
    for group in payload:
        if not isinstance(group, (list, tuple)) or len(group) < 2:
            raise ValidationError("each equivalence group needs at least two instances")
        indices = []
        for member in group:
            if not isinstance(member, Mapping):
                raise ValidationError("equivalence members must name site_id and image")
            key = (str(member.get("site_id") or ""), parse_image(member.get("image")))
            if key not in index:
                raise ValidationError(f"equivalence names an instance that was not selected: {key[0]}")
            found = index[key]
            if found in grouped:
                raise ValidationError("an instance belongs to more than one equivalence group")
            grouped.add(found)
            indices.append(found)
        groups.append(indices)
    return groups, grouped


def _same_wrapped_fractional(left, right, pbc_flags, tol: float = 1e-6) -> bool:
    delta = np.abs(np.asarray(left, dtype=float) - np.asarray(right, dtype=float))
    for axis, flag in enumerate(pbc_flags):
        if flag:
            delta[axis] = min(float(delta[axis]), 1.0 - float(delta[axis]))
    return bool(np.all(delta <= tol))


def _materialize_cluster(
    symbols,
    positions,
    occupancies,
    labels,
    disorder_groups,
    assemblies,
    mappings,
    *,
    lattice,
    pbc_flags,
    metadata,
    diagnostics,
) -> Outcome:
    from ..structure.snapshot import crystal_from_molecules, molecule_from_spec

    molecule = molecule_from_spec(
        symbols,
        positions,
        lattice=lattice,
        pbc=pbc_flags,
        occupancies=occupancies,
        labels=labels,
    )
    molecule.set_array(KEY_DISORDER_GROUP, np.asarray(disorder_groups, dtype=int))
    molecule.set_array(KEY_ASSEMBLY, np.array(assemblies))
    molecule.set_array(KEY_ATOM_ID, np.array([item["output_site_id"] for item in mappings], dtype=str))
    result = crystal_from_molecules(lattice, [molecule], pbc=pbc_flags, metadata=metadata)
    actual_ids = _ids(result.molecules[0])
    for mapping, actual in zip(mappings, actual_ids):
        mapping["output_site_id"] = actual
    return Outcome(
        crystal=result,
        mappings=mappings,
        provenance={
            "command": "materialize_selection",
            "pbc": [bool(flag) for flag in pbc_flags],
            "n_instances": len(mappings),
        },
        diagnostics=diagnostics,
    )


def _nearest_host_distance(crystal, placed: np.ndarray) -> float:
    from .analysis import minimum_image_distances

    host = np.vstack([np.asarray(molecule.positions, dtype=float) for molecule in crystal.molecules])
    placed = np.atleast_2d(np.asarray(placed, dtype=float))
    if host.size == 0 or placed.size == 0:
        return float("inf")
    delta = placed[:, None, :] - host[None, :, :]
    distances = minimum_image_distances(delta.reshape(-1, 3), crystal.lattice, crystal.pbc)
    return float(np.min(distances)) if distances.size else float("inf")


def _formulas(crystal) -> list[str]:
    return [molecule.get_chemical_formula() for molecule in crystal.molecules]


def _remove_molecule_indices(crystal, indices) -> Outcome:
    from ..structure.snapshot import crystal_from_molecules

    if not isinstance(indices, (list, tuple)) or not indices:
        raise ValidationError("molecule_indices must be a non-empty list")
    selected = {int(index) for index in indices}
    if any(index < 0 or index >= len(crystal.molecules) for index in selected):
        raise ValidationError("molecule index is outside the crystal")
    kept = [molecule.copy() for index, molecule in enumerate(crystal.molecules) if index not in selected]
    if not kept:
        raise ValidationError("remove_solvent would remove every molecule")
    result = crystal_from_molecules(
        crystal.lattice,
        kept,
        pbc=tuple(bool(value) for value in crystal.pbc),
        metadata=dict(crystal.metadata),
    )
    mappings = _match_ids(crystal, result, command="remove_solvent")
    return Outcome(
        crystal=result,
        mappings=mappings,
        provenance={"command": "remove_solvent", "molecule_indices": sorted(selected)},
    )


__all__ = ["IMPLEMENTED_COMMANDS", "Outcome", "run_operation"]
