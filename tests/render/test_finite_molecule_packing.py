"""Finite molecules stay whole in the default packing of an extended cell.

Synthetic P1 cells only. A face-crossing molecule is drawn with its short
intramolecular distance. Wrapping every site into the home cell, which cuts
that molecule, requires ``include_boundary_replicas=False`` (CLI
``--no-boundary-replicas``, viewer token ``wrap_into_cell``).
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
from ase import Atoms
from ase.io import write

from mat_viewer.cli import _display_mode
from mat_viewer.loader import build_bundle_scene
from mat_viewer.loader.structure_input import load_structure_input
from mat_viewer.render.contracts import RenderSpec, ViewSpec
from mat_viewer.render.planning import prepare_render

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
