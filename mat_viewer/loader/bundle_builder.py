"""Build canonical LoadedCrystal bundles from parsed atoms and a lattice."""

from __future__ import annotations

import copy
from typing import Any, Dict, Optional

import numpy as np

from .. import perf_log
from ..scene import build_scene_from_atoms, scene_ops
from ..structure import molcrys_bridge
from ..structure.bonds import normalize_bond_thresholds, validate_bond_scale
from ..cache_keys import fragment_table_cache_key, scene_cache_key
from .core import (
    LoadedCrystal,
    _fragment_table_from_atoms,
    _unwrapped_atoms_from_atoms,
)
from .initial_view import refine_initial_view, resolve_initial_view


def build_loaded_crystal_from_atoms(
    *,
    name: str,
    source_path: str,
    raw_atoms,
    cell,
    M,
    title: Optional[str] = None,
    preset: Optional[Dict[str, Any]] = None,
    source: str = "upload",
    view_strategy: Optional[str] = None,
    molcrys_analysis=None,
    bond_scale: float | None = None,
    bond_thresholds: dict[tuple[str, str], float] | None = None,
    scene_metadata_extra: Optional[Dict[str, Any]] = None,
    molecule_indices=None,
    source_crystal=None,
    ops=None,
    ase_source=None,
) -> LoadedCrystal:
    """Build the canonical render bundle from parsed atoms and a lattice.

    File-format adapters own parsing only. CIF, Cube, ASE, VASP and trajectory
    readers all converge here before scene construction and rendering.
    """
    ops = scene_ops() if ops is None else ops
    preset = preset or {}
    M = np.asarray(M, dtype=float)
    raw_atoms = [dict(atom) for atom in raw_atoms]
    n_atoms = len(raw_atoms)

    # Configured MCK defaults apply to every loader when a caller omits an
    # explicit policy.  Explicit keyword values always win, which keeps the
    # public API deterministic for notebooks, CLI calls, and tests.
    if bond_scale is None or bond_thresholds is None:
        from ..config import current_config

        configured = current_config().mck_overrides
        if bond_scale is None:
            configured_scale = configured.get("bond_scale")
            if configured_scale is not None:
                bond_scale = validate_bond_scale(configured_scale)
        if bond_thresholds is None:
            configured_thresholds = configured.get("bond_thresholds")
            if configured_thresholds:
                bond_thresholds = normalize_bond_thresholds(configured_thresholds)
    if bond_thresholds is not None:
        bond_thresholds = normalize_bond_thresholds(bond_thresholds)

    if source_crystal is not None and bond_scale in (None, 1.0) and not bond_thresholds:
        # A group-zero rotamer recognized by the loader needs the existing
        # synthetic PART adapter for MCK molecule identification.
        needs_parts = any(
            "_is_minor" in atom and str(atom.get("dg")) in ("0", ".", "?", "")
            for atom in raw_atoms
        )
        if not needs_parts:
            molcrys_analysis = molcrys_bridge.analyze_crystal(
                source_crystal, source_atoms=raw_atoms
            )
    if molcrys_analysis is None:
        with perf_log.time_block(
            "loader:molcrys_analyze",
            kind="event",
            structure=name,
            n_atoms=n_atoms,
        ):
            analyze_kwargs = {}
            if bond_scale is not None:
                analyze_kwargs["bond_scale"] = bond_scale
            if bond_thresholds is not None:
                analyze_kwargs["bond_thresholds"] = bond_thresholds
            if molecule_indices is not None:
                analyze_kwargs["molecule_indices"] = molecule_indices
            if ase_source is not None:
                analyze_kwargs["ase_source"] = ase_source
            molcrys_analysis = molcrys_bridge.analyze(
                raw_atoms,
                M,
                **analyze_kwargs,
            )

    with perf_log.time_block(
        "loader:select_formula_unit", kind="event", structure=name
    ):
        formula_unit_atoms = molcrys_bridge.select_formula_unit(
            raw_atoms,
            M,
            analysis=molcrys_analysis,
        )
    with perf_log.time_block("loader:unwrap_atoms", kind="event", structure=name):
        unwrapped_atoms, unwrap_overflow = _unwrapped_atoms_from_atoms(
            raw_atoms,
            cell,
            M,
            include_minor=True,
            molcrys_analysis=molcrys_analysis,
        )

    # Catalog, upload and ``serve --cif`` loads share one recommendation
    # entry point; ``view_strategy`` overrides the source's default.
    with perf_log.time_block(
        "loader:resolve_view", kind="event", structure=name, source=source
    ):
        recommendation = resolve_initial_view(
            name=name,
            source=source,
            M=M,
            preset=preset,
            view_strategy=view_strategy,
        )

    def assemble(recommendation):
        view_dir = np.asarray(recommendation.direction, dtype=float)
        up = np.asarray(recommendation.up, dtype=float)

        R = ops.view_rotation(view_dir, up)
        final_title = title or name
        with perf_log.time_block(
            "loader:build_scene_from_atoms",
            kind="event",
            structure=name,
            n_atoms=n_atoms,
        ):
            initial_scene = build_scene_from_atoms(
                name=name,
                title=final_title,
                atoms=raw_atoms,
                cell=cell,
                M=M,
                R=R,
                preset=preset,
                display_mode="formula_unit",
                ops=ops,
                formula_unit_atoms=formula_unit_atoms,
                unwrapped_atoms=unwrapped_atoms,
                bond_scale=bond_scale,
                bond_thresholds=bond_thresholds,
                molcrys_analysis=molcrys_analysis,
            )
        initial_scene["cif_path"] = source_path
        initial_scene["source_path"] = source_path
        initial_scene["view_direction"] = np.asarray(view_dir, dtype=float)
        initial_scene["up"] = np.asarray(up, dtype=float)
        # Internal (underscore) key: scene_json does not serialize it.
        initial_scene["_view_recommendation"] = recommendation.to_dict()
        initial_scene["unwrap_overflow"] = copy.deepcopy(unwrap_overflow)
        initial_scene["rings"] = copy.deepcopy(
            getattr(molcrys_analysis, "ring_records", ())
        )
        if scene_metadata_extra:
            initial_scene.update(copy.deepcopy(scene_metadata_extra))

        with perf_log.time_block(
            "loader:fragment_table_scene",
            kind="event",
            structure=name,
        ):
            fragment_table, atom_fragment_labels = _fragment_table_from_atoms(
                name,
                initial_scene["draw_atoms"],
                initial_scene["cell"],
                initial_scene["M"],
                molcrys_analysis=molcrys_analysis,
                use_source_indices=False,
                include_minor=True,
            )
        initial_scene["fragment_table"] = fragment_table
        initial_scene["atom_fragment_labels"] = atom_fragment_labels
        resolved_show_hydrogen = bool(initial_scene.get("show_hydrogen"))

        with perf_log.time_block(
            "loader:fragment_table_topology",
            kind="event",
            structure=name,
        ):
            topology_fragment_table, _ = _fragment_table_from_atoms(
                name,
                raw_atoms,
                cell,
                M,
                molcrys_analysis=molcrys_analysis,
                use_source_indices=True,
                include_minor=False,
            )

        fragment_table_cache = {
            fragment_table_cache_key(
                display_mode="formula_unit",
                show_hydrogen=resolved_show_hydrogen,
                include_boundary_replicas=True,
                include_cross_boundary_bond_endpoints=True,
                include_minor=True,
            ): (
                copy.deepcopy(fragment_table),
                list(atom_fragment_labels),
            ),
            ("topology",): (
                copy.deepcopy(topology_fragment_table),
                [],
            ),
        }
        bundle = LoadedCrystal(
            name=name,
            title=final_title,
            cif_path=source_path,
            scene=initial_scene,
            raw_atoms=raw_atoms,
            cell=cell,
            M=M,
            view_direction=np.asarray(view_dir, dtype=float).tolist(),
            up=np.asarray(up, dtype=float).tolist(),
            crystal=molcrys_analysis.crystal,
            molcrys_analysis=molcrys_analysis,
            formula_unit_atoms=[dict(atom) for atom in formula_unit_atoms],
            unwrapped_atoms=[dict(atom) for atom in unwrapped_atoms],
            unwrap_overflow=[list(component) for component in unwrap_overflow],
            scene_cache={
                scene_cache_key(
                    display_mode="formula_unit",
                    show_hydrogen=resolved_show_hydrogen,
                    bond_scale=bond_scale,
                    bond_thresholds=bond_thresholds,
                ): initial_scene
            },
            fragment_table=fragment_table,
            topology_fragment_table=topology_fragment_table,
            fragment_table_cache=fragment_table_cache,
            atom_fragment_labels=atom_fragment_labels,
            source=source,
            bond_scale=bond_scale,
            bond_thresholds=copy.deepcopy(bond_thresholds),
        )
        return bundle

    bundle = assemble(recommendation)
    refined = refine_initial_view(bundle, recommendation, entry=source, view_strategy=view_strategy)
    if refined is not None:
        bundle = assemble(refined)
    return bundle


def loaded_crystal_from_crystal(
    crystal,
    *,
    name: str,
    title: str | None = None,
    source: str = "operation",
):
    """Build a render bundle from an existing crystal without a CIF round-trip."""

    from .disorder import load_crystal_disorder, publish_disorder_resolution
    from ..structure.cif_parse import _raw_atoms_from_crystal, cell_from_matrix
    from ..structure.molcrys_bridge import analyze_crystal

    matrix = np.asarray(crystal.lattice, dtype=float).copy()
    scientific_source = crystal
    embedding = {}
    if np.linalg.matrix_rank(matrix) < 3:
        from ..structure.ase_source import display_embedding

        _, matrix, origin, _ = display_embedding(crystal.to_ase())
        crystal = crystal.copy()
        crystal.lattice = matrix
        for molecule in crystal.molecules:
            molecule.positions -= origin
            molecule.set_cell(matrix, scale_atoms=False)
            for key in ("frac_x", "frac_y", "frac_z"):
                molecule.set_array(key, None)
        embedding = {"has_lattice": False, "synthetic_cell": True, "origin_shift": origin.tolist()}
    raw_atoms, resolution = load_crystal_disorder(
        [dict(atom) for atom in _raw_atoms_from_crystal(crystal)], crystal
    )
    analysis = analyze_crystal(crystal, source_atoms=raw_atoms)
    bundle = build_loaded_crystal_from_atoms(
        name=name,
        source_path="",
        raw_atoms=raw_atoms,
        cell=cell_from_matrix(matrix),
        M=matrix,
        title=title or name,
        source=source,
        molcrys_analysis=analysis,
    )
    pbc = [bool(value) for value in crystal.pbc]
    bundle.scene = dict(bundle.scene)
    bundle.scene.update(embedding)
    bundle.crystal = scientific_source
    bundle.scene["pbc"] = list(pbc)
    bundle.scene["scientific_source"] = "molecular-crystal"
    publish_disorder_resolution(bundle, resolution)
    return bundle


def native_bundle(path, *, name, title=None, source="native"):
    from pathlib import Path

    from ..effects.native_io import native_file, read_native
    from ..effects.crystal_codec import content_digest

    path = Path(path)
    content = native_file(path, required=True)
    crystal, properties, evidence = read_native(content)
    bundle = loaded_crystal_from_crystal(crystal, name=name, title=title or name, source=source)
    bundle.cif_path = str(path)
    bundle.source_sha256 = content_digest(content)
    bundle.scientific_frame = evidence["frame_ref"]
    bundle.frame_info["scientific_properties"] = properties
    bundle.scene.update(cif_path=str(path), input_format="native")
    return bundle
