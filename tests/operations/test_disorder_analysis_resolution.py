"""Analysis-entry disorder states stay distinct from an ordered structure."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from mat_viewer.app.backend_analysis import _AnalysisBackendMixin
from mat_viewer.operations.disorder import resolve_disorder_with_crystals
from mat_viewer.structure.cif_parse import load_cif
from mat_viewer.structure.disorder_status import (
    CANDIDATES,
    DEGRADED,
    FAILURE,
    NO_DISORDER,
    candidate_resolution,
)

pytestmark = pytest.mark.filterwarnings(
    "ignore:Structure contains disorder:UserWarning"
)

ROOT = Path(__file__).resolve().parents[2]
BOUNDARY = ROOT / "tests" / "fixtures" / "synthetic_boundary_disorder.cif"
WATER = ROOT / "benchmarks" / "structures" / "molecular_water.cif"
GENERATE = (
    "molcrys_kit.analysis.disorder."
    "generate_ordered_replicas_from_disordered_sites"
)


def _fingerprint(crystal):
    rows = []
    for site in crystal.get_site_records():
        frac = tuple(round(float(value), 8) for value in site.fractional_position)
        rows.append((str(site.site_id), round(float(site.occupancy), 8), frac))
    return tuple(rows)


def _bundle(path):
    parsed = load_cif(str(path))
    return SimpleNamespace(
        cif_path=str(path),
        raw_atoms=list(parsed.atoms),
        crystal=parsed.crystal,
        scene={},
    ), parsed


def test_resolve_boundary_returns_candidates(monkeypatch):
    # Isolate this call from a solver patch left in the process cache.
    from mat_viewer.operations.disorder import clear_disorder_replica_cache

    clear_disorder_replica_cache()
    bundle, parsed = _bundle(BOUNDARY)
    before = _fingerprint(parsed.crystal)

    summaries, _stash = resolve_disorder_with_crystals(
        bundle, method="optimal", count=1
    )

    assert summaries
    assert summaries.status == CANDIDATES
    assert summaries.resolution.path == "primary"
    assert _fingerprint(parsed.crystal) == before
    clear_disorder_replica_cache()


def test_resolve_water_is_no_disorder():
    bundle, _parsed = _bundle(WATER)

    summaries, stash = resolve_disorder_with_crystals(
        bundle, method="enumerate", count=5
    )

    assert summaries == []
    assert stash == {}
    assert summaries.status == NO_DISORDER
    assert summaries.resolution.path == "occupancy"


def test_canonical_crystal_fallback_is_candidates_not_degraded(monkeypatch):
    # The fallback is the loader's own reader (charge-typed symbols take it).
    from mat_viewer.operations.disorder import clear_disorder_replica_cache

    clear_disorder_replica_cache()

    def generate(*args, **kwargs):
        if args and isinstance(args[0], str):
            raise RuntimeError("forced primary failure")
        crystal = kwargs["crystal"]
        return [(crystal, (1,))]

    monkeypatch.setattr(GENERATE, generate)
    bundle, parsed = _bundle(BOUNDARY)
    before = _fingerprint(parsed.crystal)
    host = SimpleNamespace(
        get_state=lambda _scene_id: {"structure": "boundary"},
        get_bundle=lambda _name: bundle,
    )

    summaries = _AnalysisBackendMixin.resolve_disorder(
        host, None, method="optimal", count=1
    )

    assert summaries
    assert summaries.status == CANDIDATES
    assert summaries.resolution.path == "crystal_fallback"
    categories = [item["category"] for item in summaries.resolution.warnings]
    assert "ResolverFallback" in categories
    # Kept indices from the in-memory crystal are raw-atom indices.
    assert summaries[0]["kept_raw_indices"] == [1]
    assert bundle.analysis_disorder_resolution["status"] == CANDIDATES
    assert bundle.scene["analysis_disorder_resolution"]["status"] == CANDIDATES
    assert not hasattr(bundle, "disorder_resolution")
    assert _fingerprint(parsed.crystal) == before
    clear_disorder_replica_cache()


def test_resolve_does_not_replace_the_load_time_record(monkeypatch):
    from mat_viewer.app.camera_helpers import _structure_summary
    from mat_viewer.loader.core import build_bundle_scene, build_loaded_crystal
    from mat_viewer.operations.disorder import clear_disorder_replica_cache

    clear_disorder_replica_cache()
    bundle = build_loaded_crystal(name="boundary", cif_path=str(BOUNDARY), title="b")
    assert bundle.disorder_resolution["status"] == CANDIDATES
    scene_before = build_bundle_scene(bundle, display_mode="unit_cell")

    def generate(*_args, **_kwargs):
        raise RuntimeError("forced solver error")

    monkeypatch.setattr(GENERATE, generate)
    host = SimpleNamespace(
        get_state=lambda _scene_id: {"structure": "boundary"},
        get_bundle=lambda _name: bundle,
    )
    summaries = _AnalysisBackendMixin.resolve_disorder(
        host, None, method="enumerate", count=2, seed=3
    )

    assert summaries.status == FAILURE
    assert bundle.disorder_resolution["status"] == CANDIDATES
    assert bundle.analysis_disorder_resolution["status"] == FAILURE
    assert bundle.metadata()["analysis_disorder_resolution"]["status"] == FAILURE
    # The cached scene picks up the Resolve record next to the load record.
    scene = build_bundle_scene(bundle, display_mode="unit_cell")
    assert scene is scene_before
    assert scene["disorder_resolution"]["status"] == CANDIDATES
    summary = _structure_summary(scene)
    assert "Resolve: disorder resolution failed." in summary
    assert "Loaded structure: disorder resolution failed." not in summary
    clear_disorder_replica_cache()


def test_empty_index_bridge_is_degraded(monkeypatch):
    from mat_viewer.operations.disorder import clear_disorder_replica_cache

    clear_disorder_replica_cache()
    monkeypatch.setattr(
        "mat_viewer.structure.disorder_index.map_mck_indices_to_raw",
        lambda *_args, **_kwargs: {},
    )
    bundle, _parsed = _bundle(BOUNDARY)

    summaries, _stash = resolve_disorder_with_crystals(
        bundle, method="optimal", count=1
    )

    assert summaries
    assert summaries.status == DEGRADED
    assert summaries.resolution.path == "index_map"
    assert all(row["highlight_indices"] == [] for row in summaries)
    clear_disorder_replica_cache()


def test_both_solver_paths_fail(monkeypatch):
    from mat_viewer.operations.disorder import clear_disorder_replica_cache

    clear_disorder_replica_cache()

    def generate(*_args, **_kwargs):
        raise RuntimeError("forced solver error")

    monkeypatch.setattr(GENERATE, generate)
    bundle, parsed = _bundle(BOUNDARY)
    before = _fingerprint(parsed.crystal)

    summaries, stash = resolve_disorder_with_crystals(
        bundle, method="enumerate", count=2, seed=1
    )

    assert summaries == []
    assert stash == {}
    assert summaries.status == FAILURE
    assert summaries.resolution.path == "crystal_fallback"
    assert summaries.status != NO_DISORDER
    assert _fingerprint(parsed.crystal) == before
    clear_disorder_replica_cache()


def test_empty_candidates_when_disorder_is_expected_are_a_failure(monkeypatch):
    from mat_viewer.operations.disorder import clear_disorder_replica_cache

    clear_disorder_replica_cache()
    monkeypatch.setattr(GENERATE, lambda *_args, **_kwargs: [])
    bundle, _parsed = _bundle(BOUNDARY)

    summaries, _stash = resolve_disorder_with_crystals(
        bundle, method="optimal", count=1
    )

    assert summaries == []
    assert summaries.status == FAILURE
    assert summaries.resolution.path == "empty_candidates"
    clear_disorder_replica_cache()


def test_candidate_resolution_does_not_treat_every_empty_set_as_ordered():
    ordered = {
        "candidates": [],
        "warnings": [{"category": "NoExclusiveSites", "message": "none"}],
    }
    failed = {"candidates": [], "warnings": [{"category": "RuntimeError"}]}
    fallback = {
        "candidates": [{"candidate_id": "a"}],
        "warnings": [{"category": "ResolverFallback"}],
    }
    recorded = {"candidates": [{"candidate_id": "a"}], "resolution": DEGRADED}

    assert candidate_resolution(ordered) == NO_DISORDER
    assert candidate_resolution(failed) == FAILURE
    # The fallback reads the canonical crystal; it does not lower the status.
    assert candidate_resolution(fallback) == CANDIDATES
    assert candidate_resolution(recorded) == DEGRADED
    assert candidate_resolution({"candidates": [{"candidate_id": "a"}]}) == CANDIDATES


def test_out_of_range_release_is_a_resolution_not_an_exception(monkeypatch):
    from mat_viewer.operations.disorder import clear_disorder_replica_cache

    monkeypatch.setattr(
        "mat_viewer.mck_compat.registry.installed_molcryskit_version",
        lambda: "0.11.0",
    )
    clear_disorder_replica_cache()
    bundle, _parsed = _bundle(BOUNDARY)
    host = SimpleNamespace(
        get_state=lambda _scene_id: {"structure": "boundary"},
        get_bundle=lambda _name: bundle,
    )

    summaries = _AnalysisBackendMixin.resolve_disorder(
        host, None, method="optimal", count=1
    )

    assert summaries == []
    assert summaries.status == FAILURE
    assert summaries.resolution.path == "mck_compat"
    assert summaries.resolution.error_type == "MolCrysKitCompatibilityError"
    clear_disorder_replica_cache()


def test_in_range_unverified_release_keeps_candidates_and_warns(monkeypatch):
    from mat_viewer.operations.disorder import clear_disorder_replica_cache

    monkeypatch.setattr(
        "mat_viewer.mck_compat.registry.installed_molcryskit_version",
        lambda: "0.10.2",
    )
    clear_disorder_replica_cache()
    bundle, _parsed = _bundle(BOUNDARY)

    summaries, _stash = resolve_disorder_with_crystals(
        bundle, method="optimal", count=1
    )

    assert summaries
    assert summaries.status == CANDIDATES
    categories = [item["category"] for item in summaries.resolution.warnings]
    assert "UnverifiedMolCrysKit" in categories
    clear_disorder_replica_cache()


def test_analysis_missing_source_with_partial_occupancy_is_failure():
    bundle = SimpleNamespace(
        cif_path="",
        raw_atoms=[{"occ": 0.4, "elem": "C"}],
        crystal=None,
        scene={},
    )

    summaries, _stash = resolve_disorder_with_crystals(
        bundle, method="optimal", count=1
    )

    assert summaries == []
    assert summaries.status == FAILURE
    assert summaries.resolution.path == "missing_source"


# Same input as tests/operations/test_disorder_workbench.py: one Na site at
# occupancy 0.5 and no competing component.
_LONE_PARTIAL = """data_partial
_symmetry_space_group_name_H-M 'P 1'
_cell_length_a 10
_cell_length_b 10
_cell_length_c 10
_cell_angle_alpha 90
_cell_angle_beta 90
_cell_angle_gamma 90
loop_
_atom_site_label
_atom_site_type_symbol
_atom_site_fract_x
_atom_site_fract_y
_atom_site_fract_z
_atom_site_occupancy
Na1 Na 0.1 0.2 0.3 0.5
Cl1 Cl 0.6 0.7 0.8 1.0
"""


def test_in_memory_lone_partial_occupancy_asks_the_classifier_first(tmp_path):
    # Without a CIF path the canonical classifier decides; a lone partial
    # site has no competing component, so this is not a failure.
    path = tmp_path / "partial.cif"
    path.write_text(_LONE_PARTIAL, encoding="utf-8")
    parsed = load_cif(str(path))
    bundle = SimpleNamespace(
        cif_path="",
        raw_atoms=list(parsed.atoms),
        crystal=parsed.crystal,
        scene={},
    )

    summaries, stash = resolve_disorder_with_crystals(
        bundle, method="optimal", count=1
    )

    assert summaries == []
    assert stash == {}
    assert summaries.status == NO_DISORDER
    assert summaries.resolution.path == "exclusive"


def test_in_memory_confirmed_disorder_without_a_cif_is_a_failure():
    bundle, _parsed = _bundle(BOUNDARY)
    bundle.cif_path = ""

    summaries, _stash = resolve_disorder_with_crystals(
        bundle, method="optimal", count=1
    )

    assert summaries == []
    assert summaries.status == FAILURE
    assert summaries.resolution.path == "missing_source"


def test_classifier_diagnostics_are_attached_to_the_resolution(monkeypatch):
    import warnings

    def classify(_crystal):
        warnings.warn("classifier-note", UserWarning)
        return set()

    monkeypatch.setattr(
        "mat_viewer.operations.disorder.confirmed_disorder_sites", classify
    )
    bundle = SimpleNamespace(
        cif_path="",
        raw_atoms=[{"occ": 0.5, "elem": "C"}],
        crystal=object(),
        scene={},
    )

    summaries, _stash = resolve_disorder_with_crystals(
        bundle, method="optimal", count=1
    )

    assert summaries.status == NO_DISORDER
    messages = [item["message"] for item in summaries.resolution.warnings]
    assert "classifier-note" in messages
