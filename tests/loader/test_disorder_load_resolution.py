"""Load-entry disorder states stay distinct from an ordered structure."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from mat_viewer.app.camera_helpers import _structure_summary
from mat_viewer.loader.core import build_loaded_crystal
from mat_viewer.loader.disorder import load_crystal_disorder
from mat_viewer.mck_compat.registry import MolCrysKitCompatibilityError
from mat_viewer.structure.cif_parse import load_cif
from mat_viewer.structure.disorder_status import FAILURE, NO_DISORDER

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


def test_empty_solver_result_is_degraded_not_ordered(monkeypatch):
    monkeypatch.setattr(GENERATE, lambda *_args, **_kwargs: [])
    parsed = load_cif(str(BOUNDARY))

    atoms, resolution = load_crystal_disorder(parsed.atoms, parsed.crystal)

    assert resolution.status == "degraded"
    assert resolution.path == "mck_empty"
    assert resolution.status != NO_DISORDER
    assert any(atom.get("is_disordered") for atom in atoms)
    assert not any(atom.get("_is_minor") for atom in atoms)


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
        lambda: "0.9.1",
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
        lambda: "0.9.2",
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
        lambda: "0.10.0",
    )
    raw = _equal_assembly()
    crystal = SimpleNamespace(lattice=None)

    atoms, resolution = load_crystal_disorder(raw, crystal)

    assert resolution.status == FAILURE
    assert resolution.path == "mck_error"
    assert resolution.error_type == "MolCrysKitCompatibilityError"
    assert any(atom.get("is_disordered") for atom in atoms)
    assert "_is_minor" not in raw[0]
    with pytest.raises(MolCrysKitCompatibilityError):
        from mat_viewer.mck_compat.registry import require_supported_molcryskit

        require_supported_molcryskit()
