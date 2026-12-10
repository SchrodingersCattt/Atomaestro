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


def test_primary_failure_with_crystal_fallback_is_degraded(monkeypatch):
    from mat_viewer.operations.disorder import clear_disorder_replica_cache

    clear_disorder_replica_cache()

    def generate(*args, **kwargs):
        if args and isinstance(args[0], str):
            raise RuntimeError("forced primary failure")
        crystal = kwargs["crystal"]
        return [(crystal, (0,))]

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
    assert summaries.status == DEGRADED
    assert summaries.resolution.path == "crystal_fallback"
    assert bundle.disorder_resolution["status"] == DEGRADED
    assert bundle.scene["disorder_resolution"]["status"] == DEGRADED
    assert _fingerprint(parsed.crystal) == before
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
    degraded = {
        "candidates": [{"candidate_id": "a"}],
        "warnings": [{"category": "ResolverFallback"}],
    }

    assert candidate_resolution(ordered) == NO_DISORDER
    assert candidate_resolution(failed) == FAILURE
    assert candidate_resolution(degraded) == DEGRADED
    assert candidate_resolution({"candidates": [{"candidate_id": "a"}]}) == CANDIDATES


def test_out_of_range_release_is_a_resolution_not_an_exception(monkeypatch):
    from mat_viewer.operations.disorder import clear_disorder_replica_cache

    monkeypatch.setattr(
        "mat_viewer.mck_compat.registry.installed_molcryskit_version",
        lambda: "0.10.0",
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
        lambda: "0.9.2",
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
