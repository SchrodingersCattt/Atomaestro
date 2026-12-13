"""Shared viewpoint recommendation: determinism, cache order, strategies (#330).

Fixtures are small synthetic P1 cells written to ``tmp_path``.
"""

from __future__ import annotations

import copy
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from mat_viewer.structure import molcrys_bridge
from mat_viewer.structure.cif_parse import parse_asu
from mat_viewer.viewpoint import (
    ENTRY_DEFAULT_STRATEGIES,
    VIEWPOINT_DEFAULTS_VERSION,
    auto_view_dir,
    clear_view_cache,
    default_view_strategy,
    recommend_view,
    register_view_score_weights,
)
from mat_viewer.viewpoint import core as viewpoint_core
from mat_viewer.viewpoint import search_cache

ROOT = Path(__file__).resolve().parents[2]
OCTAHEDRON = ROOT / "tests" / "fixtures" / "synthetic_ordered_octahedron.cif"

# Pinned by tests/structure/test_auto_view_degenerate.py for the same cell.
_SPREAD_VIEW = np.array([0.2538444880853779, 0.9008918702904534, -0.35207501177056233])
_SPREAD_ROWS = (
    "C1 C 0.20 0.20 0.20 1\n"
    "C2 C 0.40 0.22 0.25 1\n"
    "C3 C 0.28 0.45 0.30 1\n"
    "O1 O 0.55 0.40 0.48 1\n"
)
_TERM_KEYS = {
    "organic_plane",
    "organic_depth",
    "aspect",
    "robust_sep",
    "close_contact",
    "occlusion",
    "cluster_crowding",
    "elev_pen",
}

_HEADER = """data_{name}
_cell_length_a {a}
_cell_length_b {b}
_cell_length_c {c}
_cell_angle_alpha 90
_cell_angle_beta 90
_cell_angle_gamma 90
_space_group_name_H-M_alt 'P 1'
loop_
_space_group_symop_operation_xyz
'x, y, z'
loop_
_atom_site_label
_atom_site_type_symbol
_atom_site_fract_x
_atom_site_fract_y
_atom_site_fract_z
_atom_site_occupancy
"""


def _load(tmp_path: Path, name: str, rows: str, cell=(12.0, 12.0, 12.0)):
    path = tmp_path / f"{name}.cif"
    a, b, c = cell
    path.write_text(_HEADER.format(name=name, a=a, b=b, c=c) + rows, encoding="utf-8")
    atoms, unit_cell, matrix = parse_asu(str(path))
    return atoms, np.asarray(matrix, dtype=float).T, unit_cell


def _unit(vector) -> np.ndarray:
    array = np.asarray(vector, dtype=float)
    return array / np.linalg.norm(array)


def _analysis(atoms, *, bonds=(), molecule_of=None):
    """A contract-complete MolCrysKit analysis double for ``atoms``.

    ``molecule_of[i]`` is atom ``i``'s molecule (contiguous from 0); every
    molecule is one formula-unit member at the home image.
    """
    molecule_of = list(molecule_of or [0] * len(atoms))
    mol_indices = [
        [index for index, mol in enumerate(molecule_of) if mol == molecule]
        for molecule in range(max(molecule_of) + 1)
    ]
    sites = tuple(
        SimpleNamespace(
            global_index=index,
            molecule_index=molecule_of[index],
            local_index=mol_indices[molecule_of[index]].index(index),
            fractional_position=np.asarray(atom["frac"], dtype=float),
            image_shift=(0, 0, 0),
            site_id=None,
        )
        for index, atom in enumerate(atoms)
    )
    return SimpleNamespace(
        site_records=sites,
        bond_records=[
            {"left": left, "right": right, "right_image_shift": (0, 0, 0)}
            for left, right in bonds
        ],
        formula_unit_selection=SimpleNamespace(
            members=tuple(
                SimpleNamespace(
                    molecule_index=molecule, image_shift=(0, 0, 0), species_id=f"m{molecule}"
                )
                for molecule in range(len(mol_indices))
            )
        ),
        mol_indices=mol_indices,
        mol_cart_positions=[
            np.asarray([atoms[index]["cart"] for index in indices], dtype=float)
            for indices in mol_indices
        ],
    )


def test_entry_defaults_are_versioned_and_keep_catalog_and_render() -> None:
    assert VIEWPOINT_DEFAULTS_VERSION == 1
    assert ENTRY_DEFAULT_STRATEGIES["catalog"] == "occlusion"
    assert ENTRY_DEFAULT_STRATEGIES["render"] == "largest_face"
    assert default_view_strategy("render", has_content=True) == "content_pca"
    assert default_view_strategy("upload") == "occlusion"
    assert default_view_strategy("cli") == "occlusion"
    assert default_view_strategy("ase") == "fixed"


def test_occlusion_recommendation_is_deterministic(tmp_path: Path) -> None:
    atoms, M, cell = _load(tmp_path, "spread", _SPREAD_ROWS)
    clear_view_cache()
    first = recommend_view(atoms, M, cell, strategy="occlusion", compound_name="spread")
    clear_view_cache()
    second = recommend_view(atoms, M, cell, strategy="occlusion", compound_name="spread")

    assert first.direction == second.direction
    assert first.up == second.up
    assert not first.cached and not second.cached
    assert first.strategy == "occlusion"
    assert first.scale_policy == "dense_pairs"
    assert np.allclose(first.direction, _SPREAD_VIEW)
    view, up = auto_view_dir(atoms, M, cell, compound_name="spread")
    assert np.array_equal(view, np.asarray(first.direction))
    assert np.array_equal(up, np.asarray(first.up))
    assert set(first.terms) == _TERM_KEYS
    assert first.candidates and first.candidates_scored >= len(first.candidates)
    payload = first.to_dict()
    assert payload["strategy"] == "occlusion"
    assert payload["scale_policy"] == "dense_pairs"
    assert payload["reference"]["strategy"] == "largest_face"


def test_cache_hit_runs_no_molcrys_analysis(tmp_path: Path, monkeypatch) -> None:
    atoms, M, cell = _load(tmp_path, "spread", _SPREAD_ROWS)
    calls = {"analyze": 0, "select": 0, "provenance": 0}
    real = {
        "analyze": molcrys_bridge.analyze,
        "select": molcrys_bridge.select_formula_unit,
        "provenance": molcrys_bridge.atoms_with_site_provenance,
    }

    def counting(key):
        def wrapper(*args, **kwargs):
            calls[key] += 1
            return real[key](*args, **kwargs)

        return wrapper

    monkeypatch.setattr(molcrys_bridge, "analyze", counting("analyze"))
    monkeypatch.setattr(molcrys_bridge, "select_formula_unit", counting("select"))
    monkeypatch.setattr(
        molcrys_bridge, "atoms_with_site_provenance", counting("provenance")
    )
    clear_view_cache()
    first = recommend_view(atoms, M, cell, strategy="occlusion", compound_name="spread")
    assert calls["analyze"] >= 1 and calls["select"] >= 1
    after_first = dict(calls)

    second = recommend_view(atoms, M, cell, strategy="occlusion", compound_name="spread")

    assert calls == after_first
    assert second.cached
    assert second.direction == first.direction


def test_updating_a_registered_profile_invalidates_the_cache(
    tmp_path: Path, monkeypatch
) -> None:
    atoms, M, cell = _load(tmp_path, "spread", _SPREAD_ROWS)
    monkeypatch.setattr(viewpoint_core, "_REGISTERED_WEIGHTS", {})
    calls = {"analyze": 0}
    real_analyze = molcrys_bridge.analyze

    def counting(*args, **kwargs):
        calls["analyze"] += 1
        return real_analyze(*args, **kwargs)

    monkeypatch.setattr(molcrys_bridge, "analyze", counting)
    clear_view_cache()
    register_view_score_weights("uvp-profile", {"aspect": 0.2})
    first = recommend_view(atoms, M, cell, strategy="occlusion", compound_name="uvp-profile")
    analyzed = calls["analyze"]

    register_view_score_weights("uvp-profile", {"aspect": 20.0})
    second = recommend_view(atoms, M, cell, strategy="occlusion", compound_name="uvp-profile")

    assert first.weights["aspect"] == 0.2
    assert second.weights["aspect"] == 20.0
    assert not second.cached
    assert calls["analyze"] > analyzed
    assert second.score != pytest.approx(first.score)


def _occlusion(atoms, M, cell, analysis, **kwargs):
    return recommend_view(
        atoms,
        M,
        cell,
        strategy="occlusion",
        compound_name="spread",
        molcrys_analysis=analysis,
        **kwargs,
    )


def test_supplied_analysis_with_other_bonds_is_not_a_cache_hit(tmp_path: Path) -> None:
    atoms, M, cell = _load(tmp_path, "spread", _SPREAD_ROWS)
    clear_view_cache()

    unbonded = _occlusion(atoms, M, cell, _analysis(atoms))
    bonded = _occlusion(atoms, M, cell, _analysis(atoms, bonds=[(0, 1), (1, 2)]))

    assert not unbonded.cached
    assert not bonded.cached
    assert unbonded.exclusions["bonded_pairs"] == 0
    # Two bonds plus the 1-3 pair they span.
    assert bonded.exclusions["bonded_pairs"] == 3

    # Equal content is a hit even from a new analysis object, and the
    # endpoint order of a bond does not matter to the exclusions.
    again = _occlusion(atoms, M, cell, _analysis(atoms, bonds=[(1, 0), (2, 1)]))
    assert again.cached
    assert again.direction == bonded.direction
    assert again.exclusions == bonded.exclusions


def test_supplied_analysis_with_other_molecules_is_not_a_cache_hit(tmp_path: Path) -> None:
    atoms, M, cell = _load(tmp_path, "spread", _SPREAD_ROWS)
    clear_view_cache()

    one = _occlusion(atoms, M, cell, _analysis(atoms), selector="molecules")
    two = _occlusion(
        atoms, M, cell, _analysis(atoms, molecule_of=[0, 0, 0, 1]), selector="molecules"
    )

    assert not one.cached
    assert not two.cached


def test_occupancy_and_disorder_change_is_not_a_cache_hit(tmp_path: Path) -> None:
    atoms, M, cell = _load(tmp_path, "spread", _SPREAD_ROWS)
    analysis = _analysis(atoms)
    clear_view_cache()

    ordered = _occlusion(atoms, M, cell, analysis)
    disordered = copy.deepcopy(atoms)
    disordered[3].update({"occ": 0.5, "dg": "7", "_is_minor": True})
    minor = _occlusion(disordered, M, cell, analysis)

    assert not ordered.cached
    assert not minor.cached
    assert ordered.exclusions["minor_disorder"] == 0
    assert minor.exclusions["minor_disorder"] == 1
    assert minor.scored_atom_count == ordered.scored_atom_count - 1

    repeated = _occlusion(copy.deepcopy(disordered), M, cell, analysis)
    assert repeated.cached
    assert repeated.direction == minor.direction


def test_search_key_tracks_atom_fields_molcryskit_reads(tmp_path: Path) -> None:
    atoms, M, cell = _load(tmp_path, "spread", _SPREAD_ROWS)
    weights = viewpoint_core._resolve_view_score_weights(None)

    def key(source, analysis=None):
        return search_cache.search_key(
            source, M, cell, weights, "legacy_elements", analysis=analysis
        )

    base = key(atoms)
    assert key(copy.deepcopy(atoms)) == base
    for name, value in (("occ", 0.5), ("dg", "7"), ("da", "Z"), ("_is_minor", True)):
        changed = copy.deepcopy(atoms)
        changed[0][name] = value
        assert key(changed) != base, name
    # A supplied analysis is fingerprinted; the computed one is not.
    supplied = key(atoms, _analysis(atoms))
    assert supplied != base
    assert key(atoms, _analysis(atoms)) == supplied
    assert key(atoms, _analysis(atoms, bonds=[(0, 1)])) != supplied


def test_occlusion_prefers_a_less_occluded_view_than_the_end_on_face(
    tmp_path: Path,
) -> None:
    # Three unbonded atoms in a row along a. The largest face is b x c, so
    # largest_face looks straight down the row and every atom overlaps.
    atoms, M, cell = _load(
        tmp_path,
        "row",
        "C1 C 0.20 0.50 0.50 1\nN1 N 0.50 0.50 0.50 1\nO1 O 0.80 0.50 0.50 1\n",
        cell=(9.0, 12.0, 12.0),
    )
    clear_view_cache()
    occlusion = recommend_view(atoms, M, cell, strategy="occlusion", compound_name="row")
    face = recommend_view(atoms, M, cell, strategy="largest_face")

    assert face.axis == "a*"
    assert abs(face.direction[0]) == pytest.approx(1.0)
    reference = occlusion.reference
    assert reference["axis"] == "a*"
    assert reference["terms"]["occlusion"] > 0.5
    assert occlusion.terms["occlusion"] < 0.25 * reference["terms"]["occlusion"]
    angle = reference["angle_deg"]
    assert min(angle, 180.0 - angle) > 10.0


def test_inorganic_cell_gets_a_unit_camera_with_either_selector(tmp_path: Path) -> None:
    atoms, M, cell = _load(
        tmp_path,
        "perovskite",
        "Sr1 Sr 0.0 0.0 0.0 1\n"
        "Ti1 Ti 0.5 0.5 0.5 1\n"
        "O1 O 0.5 0.5 0.0 1\n"
        "O2 O 0.5 0.0 0.5 1\n"
        "O3 O 0.0 0.5 0.5 1\n",
        cell=(3.905, 3.905, 3.905),
    )
    clear_view_cache()
    for selector in ("legacy_elements", "molecules"):
        rec = recommend_view(
            atoms,
            M,
            cell,
            strategy="occlusion",
            compound_name="perovskite",
            selector=selector,
        )
        direction = np.asarray(rec.direction, dtype=float)
        up = np.asarray(rec.up, dtype=float)
        assert np.all(np.isfinite(direction)) and np.all(np.isfinite(up))
        assert np.isclose(np.linalg.norm(direction), 1.0, atol=1e-3)
        assert np.isclose(np.linalg.norm(up), 1.0, atol=1e-3)
        assert rec.selector == selector
        assert rec.reference is not None and "angle_deg" in rec.reference
        if rec.scale_policy == "dense_pairs":
            assert abs(float(np.dot(_unit(direction), _unit(up)))) < 1e-9
            primary_warning = any("no primary group" in item for item in rec.warnings)
            assert primary_warning == (selector == "legacy_elements")


def test_few_atoms_and_short_decompositions_keep_the_304_contract(tmp_path: Path) -> None:
    atoms, M, cell = _load(tmp_path, "one", "C1 C 0.25 0.25 0.25 1\n")
    clear_view_cache()
    one = recommend_view(atoms, M, cell, strategy="occlusion", compound_name="one")
    assert one.direction == (0.174, 0.985, 0.0)
    assert one.up == (0.0, 0.0, 1.0)
    assert one.scale_policy == "fixed_fallback"
    assert any("fewer than three" in item for item in one.warnings)

    octahedron_atoms, octahedron_cell, matrix = parse_asu(str(OCTAHEDRON))
    rec = recommend_view(
        octahedron_atoms,
        np.asarray(matrix, dtype=float).T,
        octahedron_cell,
        strategy="occlusion",
        compound_name="ordered_octahedron",
    )
    assert np.all(np.isfinite(rec.direction)) and np.all(np.isfinite(rec.up))


def test_strategy_validation_and_auto_records_its_choice() -> None:
    lattice = np.diag([3.0, 4.0, 5.0])
    with pytest.raises(ValueError, match="unknown view strategy"):
        recommend_view(M=lattice, strategy="best")
    with pytest.raises(ValueError, match="content points"):
        recommend_view(M=lattice, strategy="content_pca")
    with pytest.raises(ValueError, match="needs atoms"):
        recommend_view(M=lattice, strategy="occlusion")

    auto = recommend_view(M=lattice, strategy="auto")
    assert auto.requested_strategy == "auto"
    assert auto.strategy == "largest_face"
    assert auto.reason

    upload_default = recommend_view(M=lattice, entry="upload")
    assert upload_default.requested_strategy == "occlusion"
    assert upload_default.strategy == "fixed"
    assert upload_default.reason

    render_default = recommend_view(M=lattice, entry="render")
    assert render_default.axis == "a*"
    assert render_default.direction == pytest.approx((1.0, 0.0, 0.0))

    weighted = recommend_view(M=lattice, strategy="largest_face", weights={"occlusion": 2.0})
    assert any("ignored" in item for item in weighted.warnings)


def test_camera_spec_looks_along_the_recommended_direction() -> None:
    rec = recommend_view(M=np.diag([3.0, 4.0, 5.0]), strategy="largest_face")
    spec = rec.camera_spec(target=(1.0, 2.0, 3.0), distance=12.0)
    eye = np.asarray(spec.position) - np.asarray(spec.target)
    assert _unit(eye) == pytest.approx(np.asarray(rec.direction))
    assert np.asarray(spec.up) == pytest.approx(np.asarray(rec.up))
    assert np.linalg.norm(eye) == pytest.approx(12.0)
