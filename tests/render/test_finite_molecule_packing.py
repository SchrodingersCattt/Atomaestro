"""Finite molecules stay whole in the default packing of an extended cell.

Synthetic P1 cells only. A face-crossing molecule is drawn with its short
intramolecular distance. Wrapping every site into the home cell, which cuts
that molecule, requires ``include_boundary_replicas=False`` (CLI
``--no-boundary-replicas``, viewer token ``wrap_into_cell``).
"""

from __future__ import annotations

import argparse
import warnings
from pathlib import Path

import numpy as np
from ase import Atoms
from ase.io import write

import pytest

from mat_viewer.cli import _display_mode
from mat_viewer.loader import build_bundle_scene
from mat_viewer.loader.structure_input import load_structure_input
from mat_viewer.render.contracts import RenderSpec, ViewSpec
from mat_viewer.render.planning import prepare_render
from mat_viewer.scene.drawing_identity import atom_is_visual_copy
from mat_viewer.scene.periodic import (
    DisplayBondLengthWarning,
    source_image_identity,
)
from mat_viewer.transforms import rebuild_scene_with_atoms
from mat_viewer.transforms.pipeline import apply_one_transform

_LENGTH_ATOL = 0.05
_CELL_ATOL = 1e-6
_MOLECULAR_CC_A = 1.54
_GUEST_CC_A = 1.44
_LAYER_BOND_A = 3.2


def _write(path: Path, atoms: Atoms) -> None:
    write(path, atoms, format="vasp", direct=True, vasp5=True)


def _scene(path: Path, *, mode: str, replicas: bool):
    loaded = load_structure_input(path)
    scene = build_bundle_scene(
        loaded.frames[0].bundle,
        display_mode=mode,
        show_hydrogen=True,
        include_boundary_replicas=replicas,
        include_cross_boundary_bond_endpoints=True,
    )
    return loaded, scene


def _molecular_crystal() -> Atoms:
    """One C–C molecule stored across the a face of a 10 Å cube."""
    return Atoms(
        symbols=["C", "C", "H", "H"],
        scaled_positions=[
            [0.925, 0.5, 0.5],
            [0.079, 0.5, 0.5],
            [0.925, 0.609, 0.5],
            [0.188, 0.5, 0.5],
        ],
        cell=[10.0, 10.0, 10.0],
        pbc=True,
    )


def _layer_guest_crystal() -> Atoms:
    """A rank-2 layer in the ab plane plus a C–C guest across the c face."""
    return Atoms(
        symbols=["Pb", "I", "I", "C", "C"],
        scaled_positions=[
            [0.0, 0.0, 0.5],
            [0.5, 0.0, 0.5],
            [0.0, 0.5, 0.5],
            [0.5, 0.5, 0.960],
            [0.5, 0.5, 0.080],
        ],
        cell=[6.4, 6.4, 12.0],
        pbc=True,
    )


def _bond_lengths(scene, element: str) -> list[float]:
    lengths = []
    for bond in scene["bonds"]:
        left = scene["draw_atoms"][int(bond["i"])]
        right = scene["draw_atoms"][int(bond["j"])]
        if left["elem"] != element or right["elem"] != element:
            continue
        lengths.append(
            float(
                np.linalg.norm(
                    np.asarray(bond["end"], dtype=float)
                    - np.asarray(bond["start"], dtype=float)
                )
            )
        )
    return lengths


def _frac(atom) -> np.ndarray:
    return np.asarray(atom["frac"], dtype=float)


def _inside_closed_cell(atom) -> bool:
    fractional = _frac(atom)
    return bool(
        np.all(fractional >= -_CELL_ATOL) and np.all(fractional <= 1.0 + _CELL_ATOL)
    )


def _protrudes(atom) -> bool:
    fractional = _frac(atom)
    return bool(
        np.any(fractional < -_CELL_ATOL) or np.any(fractional > 1.0 + _CELL_ATOL)
    )


def _home_atoms(scene, element: str) -> list[dict]:
    return [
        atom
        for atom in scene["draw_atoms"]
        if atom["elem"] == element
        and not atom.get("_is_boundary_replica")
        and not atom.get("_is_bonded_image_replica")
    ]


def _pairwise_distances(atoms) -> list[float]:
    carts = [np.asarray(atom["cart"], dtype=float) for atom in atoms]
    distances = []
    for index, left in enumerate(carts):
        for right in carts[index + 1 :]:
            distances.append(float(np.linalg.norm(left - right)))
    return distances


def test_default_unit_cell_keeps_a_face_crossing_molecule(tmp_path: Path) -> None:
    path = tmp_path / "molecular.vasp"
    _write(path, _molecular_crystal())
    loaded, scene = _scene(path, mode="unit_cell", replicas=True)

    assert _display_mode(loaded, argparse.Namespace(view="auto")) == "unit_cell"
    assert scene["display_mode"] == "unit_cell"
    assert scene["connectivity_regime"] == "molecular"
    assert scene["unit_cell_boundary_replicas"] is True
    carbons = [atom for atom in scene["draw_atoms"] if atom["elem"] == "C"]
    assert any(_protrudes(atom) for atom in carbons)
    lengths = _bond_lengths(scene, "C")
    assert lengths
    assert all(abs(length - _MOLECULAR_CC_A) < _LENGTH_ATOL for length in lengths)


def test_strict_wrap_folds_the_molecular_home_sites(tmp_path: Path) -> None:
    path = tmp_path / "molecular.vasp"
    _write(path, _molecular_crystal())
    _loaded, scene = _scene(path, mode="unit_cell", replicas=False)
    homes = _home_atoms(scene, "C")
    assert len(homes) == 2
    assert all(_inside_closed_cell(atom) for atom in homes)
    distances = _pairwise_distances(homes)
    assert len(distances) == 1
    assert distances[0] > 8.0
    assert abs(distances[0] - _MOLECULAR_CC_A) > 1.0


def _assert_contact_instances(scene) -> None:
    """Every kept bond is the source contact between consistent instances."""
    assert scene["_rejected_bond_count"] == 0
    sources = scene["_canonical_source_atoms"]
    seen: set[tuple] = set()
    for index, atom in enumerate(scene["draw_atoms"]):
        identity = source_image_identity(atom, sources, index)
        assert identity is not None
        assert identity not in seen
        seen.add(identity)
    for bond in scene["bonds"]:
        left = scene["draw_atoms"][int(bond["i"])]
        right = scene["draw_atoms"][int(bond["j"])]
        length = float(
            np.linalg.norm(
                np.asarray(bond["end"], dtype=float)
                - np.asarray(bond["start"], dtype=float)
            )
        )
        assert abs(length - float(bond["distance"])) < _CELL_ATOL
        left_id = source_image_identity(left, sources, int(bond["i"]))
        right_id = source_image_identity(right, sources, int(bond["j"]))
        assert left_id is not None and right_id is not None
        shift = tuple(int(value) for value in bond["right_image_shift"])
        delta = tuple(right_id[1][axis] - left_id[1][axis] for axis in range(3))
        assert delta == shift or delta == tuple(-value for value in shift)


def _repeat(scene, loaded, counts):
    return apply_one_transform(
        scene,
        {"kind": "repeat", "params": {"a": counts[0], "b": counts[1], "c": counts[2]}},
        bundle=loaded.frames[0].bundle,
    )


def test_repeat_preserves_every_bond_of_each_face_crossing_molecule(tmp_path: Path):
    path = tmp_path / "molecule.vasp"
    _write(path, _molecular_crystal())
    loaded, scene = _scene(path, mode="unit_cell", replicas=True)
    from mat_viewer.renderer import build_figure

    style = {**scene["style"], "material": "mesh"}
    base_figure = build_figure(scene, style, force_quality=True, include_interaction_traces=False)
    repeated = apply_one_transform(
        scene, {"kind": "repeat", "params": {"a": 2, "b": 2, "c": 2}},
        bundle=loaded.frames[0].bundle,
    )
    atoms = repeated["draw_atoms"]
    assert len(atoms) == 8 * 4
    assert len(repeated["bonds"]) == 8 * 3
    assert len(_bond_lengths(repeated, "C")) == 8
    assert repeated.get("_mesh_trace_cache") is not scene.get("_mesh_trace_cache")
    _assert_contact_instances(repeated)
    for bond in repeated["bonds"]:
        a, b = atoms[bond["i"]], atoms[bond["j"]]
        assert a["image_shift"] == b["image_shift"]
        assert abs(np.linalg.norm(a["cart"] - b["cart"]) - bond["distance"]) < _CELL_ATOL
    repeat_figure = build_figure(repeated, style, force_quality=True, include_interaction_traces=False)
    assert repeated["_mesh_trace_cache"] is not scene["_mesh_trace_cache"]
    assert len(scene["_mesh_trace_cache"]) >= 1
    def atom_vertices(figure):
        return sum(len(t.x) for t in figure.data if (t.meta or {}).get("mv_role") == "atom")
    assert atom_vertices(repeat_figure) == 4 * atom_vertices(base_figure)


def test_cartesian_extent_does_not_turn_a_rank_zero_fragment_into_a_framework():
    from mat_viewer.render.boundary_replicas import expand_boundary_replicas

    fractions = (0.1, 0.45, 0.8, 1.15)
    atoms = [{"elem": "C", "frac": np.array([x, .5, .5]), "cart": np.array([10*x, 5., 5.]),
              "_source_index": i, "_source_molecule_index": 0, "_periodic_component_rank": 0}
             for i, x in enumerate(fractions)]
    shown = expand_boundary_replicas(atoms, np.eye(3) * 10, ranked_components=True)
    home = [a for a in shown if not a.get("_is_boundary_replica")]
    assert np.ptp([a["frac"][0] for a in home]) > 1
    np.testing.assert_allclose(np.diff([a["cart"][0] for a in home]), [3.5]*3)


def _polymer() -> Atoms:
    """Four carbons along a, bonded into a rank-1 chain."""
    return Atoms(
        symbols=["C", "C", "C", "C"],
        scaled_positions=[
            [0.0, 0.5, 0.5],
            [0.25, 0.5, 0.5],
            [0.5, 0.5, 0.5],
            [0.75, 0.5, 0.5],
        ],
        cell=[6.16, 10.0, 10.0],
        pbc=True,
    )


def test_rank_one_chain_repeat_keeps_every_contact(tmp_path: Path) -> None:
    path = tmp_path / "chain.vasp"
    _write(path, _polymer())
    loaded, scene = _scene(path, mode="unit_cell", replicas=True)
    assert scene["connectivity_rank"] >= 1
    home = [atom for atom in scene["draw_atoms"] if not atom_is_visual_copy(atom)]
    copies = [atom for atom in scene["draw_atoms"] if atom_is_visual_copy(atom)]
    # The closed cell draws C1 again at x = 1; the closed 2x1x1 block draws
    # it once more at x = 2 (the interior x = 1 copy is the second cell's C1).
    assert len(copies) == 1
    repeated = _repeat(scene, loaded, (2, 1, 1))
    assert len(repeated["draw_atoms"]) == len(home) * 2 + 1
    assert len(repeated["bonds"]) == len(repeated["draw_atoms"]) - 1
    assert any(
        repeated["draw_atoms"][int(bond["i"])]["image_shift"]
        != repeated["draw_atoms"][int(bond["j"])]["image_shift"]
        for bond in repeated["bonds"]
    )
    _assert_contact_instances(repeated)


def test_formula_unit_chain_repeat_restores_the_intercell_contact(
    tmp_path: Path,
) -> None:
    path = tmp_path / "chain.vasp"
    _write(path, _polymer())
    loaded, scene = _scene(path, mode="formula_unit", replicas=True)
    assert scene["display_mode"] == "formula_unit"
    assert scene["connectivity_rank"] >= 1
    assert len(scene["bonds"]) == len(scene["draw_atoms"]) - 1
    repeated = _repeat(scene, loaded, (2, 1, 1))
    assert len(repeated["draw_atoms"]) == len(scene["draw_atoms"]) * 2
    assert len(repeated["bonds"]) == len(repeated["draw_atoms"]) - 1
    _assert_contact_instances(repeated)


def test_boundary_repeat_does_not_stack_replicas_or_drop_contacts(
    tmp_path: Path,
) -> None:
    path = tmp_path / "layer_guest.vasp"
    _write(path, _layer_guest_crystal())
    loaded, scene = _scene(path, mode="unit_cell", replicas=True)
    assert any(atom_is_visual_copy(atom) for atom in scene["draw_atoms"])
    home = [atom for atom in scene["draw_atoms"] if not atom_is_visual_copy(atom)]
    layer_copies = [
        atom
        for atom in scene["draw_atoms"]
        if atom_is_visual_copy(atom) and atom["elem"] in {"Pb", "I"}
    ]
    # The closed cell closes the layer with 3 Pb and 2 I copies on the a/b
    # faces. Each of the two stacked layers of the 1x1x2 block is closed the
    # same way; the rank-0 guest keeps its whole-fragment repeat.
    assert len(layer_copies) == 5
    repeated = _repeat(scene, loaded, (1, 1, 2))
    assert len(repeated["draw_atoms"]) == 2 * (len(home) + len(layer_copies))
    # Per closed layer: 4 I sites x 2 Pb neighbours = 8 Pb-I bonds; plus one
    # C-C bond per guest image.
    assert len(repeated["bonds"]) == 2 * 8 + 2
    _assert_contact_instances(repeated)
    guest = _bond_lengths(repeated, "C")
    assert guest
    assert all(abs(length - _GUEST_CC_A) < _LENGTH_ATOL for length in guest)


def test_formula_unit_repeat_keeps_guest_and_layer_contacts(tmp_path: Path) -> None:
    path = tmp_path / "layer_guest.vasp"
    _write(path, _layer_guest_crystal())
    loaded, scene = _scene(path, mode="formula_unit", replicas=True)
    assert scene["display_mode"] == "formula_unit"
    assert scene["connectivity_rank"] >= 1
    repeated = _repeat(scene, loaded, (1, 1, 2))
    assert len(repeated["draw_atoms"]) == len(scene["draw_atoms"]) * 2
    assert len(repeated["bonds"]) == len(scene["bonds"]) * 2
    _assert_contact_instances(repeated)
    guest = _bond_lengths(repeated, "C")
    assert len(guest) == 2
    assert all(abs(length - _GUEST_CC_A) < _LENGTH_ATOL for length in guest)


def test_large_repeat_grid_keeps_contacts_and_a_private_mesh_cache(
    tmp_path: Path,
) -> None:
    path = tmp_path / "molecule.vasp"
    _write(path, _molecular_crystal())
    loaded, scene = _scene(path, mode="unit_cell", replicas=True)
    from mat_viewer.renderer import build_figure

    style = {**scene["style"], "material": "mesh", "show_axes": False, "show_labels": False}
    build_figure(scene, style, include_interaction_traces=False)
    home = [atom for atom in scene["draw_atoms"] if not atom_is_visual_copy(atom)]
    repeated = _repeat(scene, loaded, (4, 4, 2))
    assert len(repeated["draw_atoms"]) == len(home) * 32
    assert len(repeated["bonds"]) == 32 * 3
    _assert_contact_instances(repeated)
    build_figure(repeated, style, include_interaction_traces=False)
    assert repeated["_mesh_trace_cache"] is not scene["_mesh_trace_cache"]
    assert len(scene["_mesh_trace_cache"]) >= 1
    assert len(repeated["_mesh_trace_cache"]) >= 1


def _contract_pair(*, distance, separation: float):
    left = {
        "elem": "C",
        "label": "C1",
        "cart": np.array([0.0, 0.0, 0.0]),
        "frac": np.array([0.0, 0.0, 0.0]),
        "occ": 1.0,
        "_source_index": 0,
        "_wrapped_frac": np.array([0.0, 0.0, 0.0]),
        "_source_molecule_index": 0,
    }
    right = {
        "elem": "C",
        "label": "C2",
        "cart": np.array([separation, 0.0, 0.0]),
        "frac": np.array([0.2, 0.0, 0.0]),
        "occ": 1.0,
        "_source_index": 1,
        "_wrapped_frac": np.array([0.2, 0.0, 0.0]),
        "_source_molecule_index": 0,
    }
    record = {
        "left": 0,
        "right": 1,
        "right_image_shift": [0, 0, 0],
        "role": "covalent",
    }
    if distance is not None:
        record["distance"] = distance
    scene = {
        "draw_atoms": [left, right],
        "bonds": [],
        "cell": (10.0, 10.0, 10.0, 90.0, 90.0, 90.0),
        "M": np.diag([10.0, 10.0, 10.0]),
        "view_x": np.array([1.0, 0.0, 0.0]),
        "view_y": np.array([0.0, 1.0, 0.0]),
        "view_z": np.array([0.0, 0.0, 1.0]),
        "style": {},
        "_canonical_source_atoms": [dict(left), dict(right)],
        "_canonical_site_records": [
            {"global_index": 0, "molecule_index": 0, "local_index": 0},
            {"global_index": 1, "molecule_index": 0, "local_index": 1},
        ],
        "_canonical_bond_records": [record],
    }
    return scene


def test_bond_length_filter_counts_and_warns_instead_of_dropping_silently():
    recorded = _contract_pair(distance=1.54, separation=8.0)
    with pytest.warns(DisplayBondLengthWarning, match="dropped 1 display bond"):
        rebuilt = rebuild_scene_with_atoms(recorded, recorded["draw_atoms"])
    assert rebuilt["bonds"] == []
    assert rebuilt["_rejected_bond_count"] == 1

    legacy = _contract_pair(distance=None, separation=8.0)
    with pytest.warns(DisplayBondLengthWarning, match="dropped 1 display bond"):
        legacy_rebuilt = rebuild_scene_with_atoms(legacy, legacy["draw_atoms"])
    assert legacy_rebuilt["bonds"] == []
    assert legacy_rebuilt["_rejected_bond_count"] == 1

    kept = _contract_pair(distance=1.54, separation=1.54)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        kept_rebuilt = rebuild_scene_with_atoms(kept, kept["draw_atoms"])
    assert not any(issubclass(item.category, DisplayBondLengthWarning) for item in caught)
    assert len(kept_rebuilt["bonds"]) == 1
    assert kept_rebuilt["_rejected_bond_count"] == 0


def test_default_unit_cell_completes_a_guest_and_wraps_the_layer(
    tmp_path: Path,
) -> None:
    path = tmp_path / "layer_guest.vasp"
    _write(path, _layer_guest_crystal())
    loaded, scene = _scene(path, mode="unit_cell", replicas=True)

    assert _display_mode(loaded, argparse.Namespace(view="auto")) == "unit_cell"
    assert scene["display_mode"] == "unit_cell"
    assert scene["connectivity_regime"] == "extended"
    assert scene["connectivity_rank"] == 2
    assert scene["is_inorganic_solid"] is False
    carbons = [atom for atom in scene["draw_atoms"] if atom["elem"] == "C"]
    assert any(_protrudes(atom) for atom in carbons)
    guest_lengths = _bond_lengths(scene, "C")
    assert guest_lengths
    assert all(abs(length - _GUEST_CC_A) < _LENGTH_ATOL for length in guest_lengths)
    framework = [
        atom for atom in scene["draw_atoms"] if atom["elem"] in {"Pb", "I"}
    ]
    assert framework
    assert all(_inside_closed_cell(atom) for atom in framework)
    layer_lengths = [
        float(
            np.linalg.norm(
                np.asarray(bond["end"], dtype=float)
                - np.asarray(bond["start"], dtype=float)
            )
        )
        for bond in scene["bonds"]
        if {
            scene["draw_atoms"][int(bond["i"])]["elem"],
            scene["draw_atoms"][int(bond["j"])]["elem"],
        }
        == {"Pb", "I"}
    ]
    assert layer_lengths
    assert all(abs(length - _LAYER_BOND_A) < _LENGTH_ATOL for length in layer_lengths)

    plan = prepare_render(
        loaded,
        view=ViewSpec(display="unit_cell", include_boundary_replicas=True),
        render=RenderSpec(
            representation="ball_stick",
            backend="cpu",
            show_cell=True,
            show_axes=False,
            show_labels=False,
            show_hydrogen=True,
            shading="flat",
            sphere_detail=(4, 6),
            cylinder_sides=6,
        ),
    )
    assert any(
        primitive.metadata.get("kind") == "unit_cell" for primitive in plan.primitives
    )
    centres = [
        np.asarray(primitive.metadata["_raster_center"], dtype=float)
        for primitive in plan.primitives
        if primitive.metadata.get("kind") == "atom"
        and primitive.metadata.get("element") == "C"
    ]
    assert len(centres) >= 2
    separations = [
        float(np.linalg.norm(left - right))
        for index, left in enumerate(centres)
        for right in centres[index + 1 :]
    ]
    assert any(abs(separation - _GUEST_CC_A) < _LENGTH_ATOL for separation in separations)


def test_strict_wrap_cuts_the_guest_in_an_extended_cell(tmp_path: Path) -> None:
    path = tmp_path / "layer_guest.vasp"
    _write(path, _layer_guest_crystal())
    _loaded, scene = _scene(path, mode="unit_cell", replicas=False)
    carbons = [atom for atom in scene["draw_atoms"] if atom["elem"] == "C"]
    assert len(carbons) == 2
    assert all(_inside_closed_cell(atom) for atom in carbons)
    assert not any(_protrudes(atom) for atom in carbons)
    distances = _pairwise_distances(carbons)
    assert distances[0] > 8.0
    assert all(abs(length - _GUEST_CC_A) > 1.0 for length in _bond_lengths(scene, "C"))
    framework = [
        atom for atom in scene["draw_atoms"] if atom["elem"] in {"Pb", "I"}
    ]
    assert framework
    assert all(_inside_closed_cell(atom) for atom in framework)


def test_formula_unit_keeps_the_guest_whole_in_an_extended_cell(
    tmp_path: Path,
) -> None:
    path = tmp_path / "layer_guest.vasp"
    _write(path, _layer_guest_crystal())
    _loaded, scene = _scene(path, mode="formula_unit", replicas=True)
    assert scene["display_mode"] == "formula_unit"
    assert scene["connectivity_regime"] == "extended"
    guest_lengths = _bond_lengths(scene, "C")
    assert guest_lengths
    assert all(abs(length - _GUEST_CC_A) < _LENGTH_ATOL for length in guest_lengths)
    carbons = _home_atoms(scene, "C")
    assert len(carbons) >= 2
    assert min(_pairwise_distances(carbons)) < _GUEST_CC_A + _LENGTH_ATOL
    framework = [
        atom for atom in scene["draw_atoms"] if atom["elem"] in {"Pb", "I"}
    ]
    assert framework
    assert all(_inside_closed_cell(atom) for atom in framework)
