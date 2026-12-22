"""Load-entry disorder states stay distinct from an ordered structure."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from mat_viewer.app.camera_helpers import _structure_summary
from mat_viewer.loader.core import build_bundle_scene, build_loaded_crystal
from mat_viewer.loader.disorder import load_crystal_disorder
from mat_viewer.mck_compat.registry import MolCrysKitCompatibilityError
from mat_viewer.structure.cif_parse import load_cif
from mat_viewer.structure.disorder_status import (
    FAILURE,
    NO_DISORDER,
    DisorderResolution,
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
        rows.append(
            (
                str(site.site_id),
                round(float(site.occupancy), 8),
                str(site.disorder_group),
                frac,
            )
        )
    return tuple(rows)


def _keys(atoms):
    return [tuple(sorted(atom)) for atom in atoms]


def _equal_assembly():
    return [
        {"label": "C1A", "elem": "C", "occ": 0.5, "da": "A", "dg": "1"},
        {"label": "C1B", "elem": "C", "occ": 0.5, "da": "A", "dg": "2"},
    ]


def test_loaded_boundary_reports_candidates_and_keeps_the_source():
    parsed = load_cif(str(BOUNDARY))
    before_sites = _fingerprint(parsed.crystal)
    before_keys = _keys(parsed.atoms)

    bundle = build_loaded_crystal(
        name="boundary",
        cif_path=str(BOUNDARY),
        title="boundary",
    )

    assert bundle.disorder_resolution["status"] == "candidates"
    assert bundle.disorder_resolution["path"] == "mck"
    assert bundle.scene["disorder_resolution"]["status"] == "candidates"
    assert _fingerprint(parsed.crystal) == before_sites
    assert _keys(parsed.atoms) == before_keys
    summary = _structure_summary(bundle.scene)
    assert "no disorder detected" not in summary
    assert "disorder" in summary


def test_loaded_water_reports_no_disorder():
    bundle = build_loaded_crystal(name="water", cif_path=str(WATER), title="water")

    assert bundle.disorder_resolution["status"] == NO_DISORDER
    assert bundle.disorder_resolution["path"] == "detector"
    summary = _structure_summary(bundle.scene)
    assert "no disorder detected" in summary
    assert "resolution failed" not in summary


def test_forced_solver_error_is_failure_not_ordered(monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError("forced solver error")

    monkeypatch.setattr(GENERATE, boom)
    parsed = load_cif(str(BOUNDARY))
    before_sites = _fingerprint(parsed.crystal)
    before_keys = _keys(parsed.atoms)

    atoms, resolution = load_crystal_disorder(parsed.atoms, parsed.crystal)

    assert resolution.status == FAILURE
    assert resolution.path == "mck_error"
    assert resolution.error_type == "RuntimeError"
    assert any(atom.get("is_disordered") for atom in atoms)
    assert all(atom.get("disorder_resolved") is False for atom in atoms if atom.get("is_disordered"))
    assert _fingerprint(parsed.crystal) == before_sites
    assert _keys(parsed.atoms) == before_keys
    assert not any("_is_minor" in atom for atom in parsed.atoms)


def test_empty_solver_result_is_a_failure_as_in_resolve(monkeypatch):
    # Same decision as Resolve's ``empty_candidates`` (docs/agents/effects_api.md).
    monkeypatch.setattr(GENERATE, lambda *_args, **_kwargs: [])
    parsed = load_cif(str(BOUNDARY))

    atoms, resolution = load_crystal_disorder(parsed.atoms, parsed.crystal)

    assert resolution.status == FAILURE
    assert resolution.path == "mck_empty"
    assert any(atom.get("is_disordered") for atom in atoms)
    assert not any(atom.get("_is_minor") for atom in atoms)


def test_malformed_solver_result_is_a_failure(monkeypatch):
    monkeypatch.setattr(GENERATE, lambda *_args, **_kwargs: ["not-a-pair"])
    parsed = load_cif(str(BOUNDARY))

    atoms, resolution = load_crystal_disorder(parsed.atoms, parsed.crystal)

    assert resolution.status == FAILURE
    assert resolution.path == "mck_malformed"
    assert any(atom.get("is_disordered") for atom in atoms)


def _failed_boundary(monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError("forced solver error")

    monkeypatch.setattr(GENERATE, boom)
    bundle = build_loaded_crystal(
        name="boundary",
        cif_path=str(BOUNDARY),
        title="boundary",
    )
    monkeypatch.undo()
    assert bundle.disorder_resolution["status"] == FAILURE
    return bundle


def _says_failed(scene):
    summary = _structure_summary(scene)
    return "disorder resolution failed" in summary and "no disorder detected" not in summary


@pytest.mark.parametrize(
    ("display_mode", "show_hydrogen"),
    [("unit_cell", True), ("formula_unit", False), ("cluster", True)],
)
def test_failed_load_survives_display_rebuilds(monkeypatch, display_mode, show_hydrogen):
    bundle = _failed_boundary(monkeypatch)

    scene = build_bundle_scene(
        bundle, display_mode=display_mode, show_hydrogen=show_hydrogen
    )
    again = build_bundle_scene(
        bundle, display_mode=display_mode, show_hydrogen=show_hydrogen
    )

    assert scene["disorder_resolution"]["status"] == FAILURE
    assert again["disorder_resolution"]["status"] == FAILURE
    assert _says_failed(scene)
    assert bundle.metadata()["disorder_resolution"]["status"] == FAILURE


def test_failed_load_survives_a_bond_policy_reload(monkeypatch):
    import threading

    from mat_viewer.app.bond_policy import reload_bond_policy

    bundle = _failed_boundary(monkeypatch)
    calls = []
    state_lock = threading.RLock()

    def bump_version():
        # ``reload_bond_policy`` refreshes scene clocks under the backend
        # state lock and bumps the version inside that same section.
        assert state_lock._is_owned()
        calls.append("version")

    # The parts of ViewerBackend that ``reload_bond_policy`` touches: the
    # bundle lock for the rebuild, then the state lock and the scene store
    # (empty here, so no scene clock moves) for the refresh.
    backend = SimpleNamespace(
        _bundle_lock=threading.RLock(),
        _lock=state_lock,
        scene_store=SimpleNamespace(scenes={}, active_id=None),
        _render_revisions={},
        bundles={"boundary": bundle},
        preset={},
        _invalidate_figure_cache=lambda: calls.append("figure"),
        _bump_version=bump_version,
    )

    reload_bond_policy(backend, SimpleNamespace(mck_overrides={"bond_scale": 1.1}))

    assert calls == ["figure", "version"]
    assert bundle.bond_scale == pytest.approx(1.1)
    assert bundle.disorder_resolution["status"] == FAILURE
    assert bundle.scene["disorder_resolution"]["status"] == FAILURE
    assert bundle.metadata()["disorder_resolution"]["status"] == FAILURE
    scene = build_bundle_scene(bundle, display_mode="unit_cell", show_hydrogen=True)
    assert _says_failed(scene)


def test_operation_bundle_scene_cache_keeps_the_resolution(monkeypatch):
    from mat_viewer.loader import bundle_builder, disorder

    parsed = load_cif(str(BOUNDARY))
    real = disorder.load_crystal_disorder

    def failed(raw_atoms, crystal):
        atoms, _resolution = real(raw_atoms, crystal)
        return atoms, DisorderResolution(FAILURE, "forced", path="mck_error")

    monkeypatch.setattr(disorder, "load_crystal_disorder", failed)
    bundle = bundle_builder.loaded_crystal_from_crystal(
        parsed.crystal, name="operation", source="operation"
    )
    monkeypatch.undo()

    # The default scene is a cache hit on the scene built before the bundle's
    # scene was copied; it still carries the load-time record.
    scene = build_bundle_scene(bundle)
    assert scene is not bundle.scene
    assert scene["disorder_resolution"]["status"] == FAILURE
    assert _says_failed(scene)


def test_failed_load_summary_does_not_say_the_structure_is_ordered(monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError("forced solver error")

    monkeypatch.setattr(GENERATE, boom)
    bundle = build_loaded_crystal(
        name="boundary",
        cif_path=str(BOUNDARY),
        title="boundary",
    )

    assert bundle.disorder_resolution["status"] == FAILURE
    summary = _structure_summary(bundle.scene)
    assert "no disorder detected" not in summary
    assert "disorder resolution failed" in summary
    assert "not reported as ordered" in summary


def test_verified_in_range_release_still_tags_major_and_minor(monkeypatch):
    monkeypatch.setattr(
        "mat_viewer.mck_compat.registry.installed_molcryskit_version",
        lambda: "0.11.0",
    )
    parsed = load_cif(str(BOUNDARY))

    atoms, resolution = load_crystal_disorder(parsed.atoms, parsed.crystal)

    assert resolution.status == "candidates"
    assert resolution.path == "mck"
    assert not any(
        item.get("category") == "UnverifiedMolCrysKit" for item in resolution.warnings
    )
    minor = sum(atom.get("_is_minor") is True for atom in atoms)
    major = sum(atom.get("_is_minor") is False for atom in atoms)
    assert minor == 1
    assert major == 1


def test_unverified_in_range_release_tags_disorder_and_warns(monkeypatch):
    monkeypatch.setattr(
        "mat_viewer.mck_compat.registry.installed_molcryskit_version",
        lambda: "0.11.1",
    )
    parsed = load_cif(str(BOUNDARY))

    atoms, resolution = load_crystal_disorder(parsed.atoms, parsed.crystal)

    assert resolution.status == "candidates"
    assert any(
        item.get("category") == "UnverifiedMolCrysKit" for item in resolution.warnings
    )
    assert any(atom.get("_is_minor") for atom in atoms)
    assert any(atom.get("is_disordered") for atom in atoms)


def test_unsupported_molcryskit_is_a_load_failure(monkeypatch):
    monkeypatch.setattr(
        "mat_viewer.mck_compat.registry.installed_molcryskit_version",
        lambda: "0.12.0",
    )
    raw = _equal_assembly()
    crystal = SimpleNamespace(lattice=None)

    atoms, resolution = load_crystal_disorder(raw, crystal)

    assert resolution.status == FAILURE
    assert resolution.path == "mck_compat"
    assert resolution.error_type == "MolCrysKitCompatibilityError"
    assert "outside the declared range" in resolution.detail
    assert any(atom.get("is_disordered") for atom in atoms)
    assert "_is_minor" not in raw[0]
    with pytest.raises(MolCrysKitCompatibilityError):
        from mat_viewer.mck_compat.registry import require_supported_molcryskit

        require_supported_molcryskit()
