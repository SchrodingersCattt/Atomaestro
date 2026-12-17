"""The bond adapter runs inside the declared MolCrysKit support range."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 CI
    import tomli as tomllib

from mat_viewer.effects import EffectSession
from mat_viewer.mck_compat import registry
from mat_viewer.mck_compat.bonds import rewrite_reoriented_bond_records
from mat_viewer.mck_compat.registry import (
    DECLARED_RANGE,
    MolCrysKitCompatibilityError,
    require_supported_molcryskit,
    unverified_release_warning,
)
from mat_viewer.workbench.service import import_file

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "fixtures" / "scientific_construction.cif"


@pytest.mark.parametrize(
    ("found", "outcome"),
    [
        ("0.9.0", "verified"),
        ("0.9.1", "verified"),
        ("0.10.0", "verified"),
        ("0.10.0+local.7", "verified"),
        ("0.10.1", "warning"),
        ("0.9", "verified"),
        ("0.9.1+local.7", "verified"),
        ("0.9.2", "warning"),
        ("0.9.1.post1", "warning"),
        ("0.9.1-1", "warning"),
        ("0.9.1rc1", "warning"),
        ("0.9.1.RC1", "warning"),
        ("0.9.2.dev0+g1234abc", "warning"),
        ("0.9.0.post2.dev3", "warning"),
        ("v0.9.5", "warning"),
        ("0.8.0", "refuse"),
        ("0.9.0rc1", "refuse"),
        ("0.9.0.dev4", "refuse"),
        ("0.11.0", "refuse"),
        ("0.11.0.dev0", "refuse"),
        ("0.11.0rc1", "refuse"),
        ("0.11.0+local", "refuse"),
        ("1!0.9.1", "refuse"),
    ],
)
def test_version_gate_matches_the_declared_range(monkeypatch, found, outcome):
    monkeypatch.setattr(
        "mat_viewer.mck_compat.registry.installed_molcryskit_version",
        lambda: found,
    )

    if outcome == "refuse":
        with pytest.raises(MolCrysKitCompatibilityError) as caught:
            require_supported_molcryskit()
        assert caught.value.reason == registry.OUT_OF_RANGE
        assert "outside the declared range" in str(caught.value)
        assert unverified_release_warning(found) is None
        return
    assert require_supported_molcryskit() == found
    notice = unverified_release_warning(found)
    if outcome == "verified":
        assert notice is None
    else:
        assert notice["category"] == "UnverifiedMolCrysKit"
        assert found in notice["message"]


@pytest.mark.parametrize("found", ["", "unknown", "0.9.x", "0.9.1 beta", "0..9"])
def test_unparseable_version_is_not_reported_as_out_of_range(monkeypatch, found):
    monkeypatch.setattr(
        "mat_viewer.mck_compat.registry.installed_molcryskit_version",
        lambda: found,
    )

    with pytest.raises(MolCrysKitCompatibilityError) as caught:
        require_supported_molcryskit()

    assert caught.value.reason == registry.UNPARSEABLE
    assert "outside the declared range" not in str(caught.value)
    assert "PEP 440" in caught.value.detail
    assert registry.classify_release(found) == registry.UNPARSEABLE
    assert unverified_release_warning(found) is None


def test_declared_range_matches_pyproject():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    requirement = next(
        item
        for item in project["project"]["dependencies"]
        if item.replace("_", "-").lower().startswith("molcrys-kit")
    )
    specifier = requirement.split("]", 1)[1] if "]" in requirement else requirement
    specifier = specifier.removeprefix("molcrys-kit").split(";", 1)[0]
    clauses = sorted(part.strip() for part in specifier.split(","))
    assert clauses == sorted(part.strip() for part in DECLARED_RANGE.split(","))


def _metadata_missing(_name):
    raise PackageNotFoundError("molcrys-kit")


def test_missing_dist_info_falls_back_to_the_module_version(monkeypatch):
    registry.clear_installed_version_cache()
    monkeypatch.setattr(registry, "version", _metadata_missing)
    monkeypatch.setattr(
        registry, "import_module", lambda _name: SimpleNamespace(__version__="0.9.1")
    )
    try:
        assert registry.installed_molcryskit_version() == "0.9.1"
        assert require_supported_molcryskit() == "0.9.1"
    finally:
        registry.clear_installed_version_cache()


def test_importable_module_without_a_version_is_unparseable(monkeypatch):
    registry.clear_installed_version_cache()
    monkeypatch.setattr(registry, "version", _metadata_missing)
    monkeypatch.setattr(registry, "import_module", lambda _name: SimpleNamespace())
    try:
        with pytest.raises(MolCrysKitCompatibilityError) as caught:
            require_supported_molcryskit()
        assert caught.value.reason == registry.UNPARSEABLE
    finally:
        registry.clear_installed_version_cache()


def test_missing_molcryskit_is_reported_as_not_installed(monkeypatch):
    registry.clear_installed_version_cache()
    monkeypatch.setattr(registry, "version", _metadata_missing)

    def not_importable(_name):
        raise ImportError("no molcrys_kit")

    monkeypatch.setattr(registry, "import_module", not_importable)
    try:
        with pytest.raises(MolCrysKitCompatibilityError) as caught:
            require_supported_molcryskit()
        assert caught.value.reason == registry.NOT_INSTALLED
        assert registry.installed_version_token() == "unavailable"
    finally:
        registry.clear_installed_version_cache()


def test_installed_version_is_read_once_per_process(monkeypatch):
    calls = []

    def counted(name):
        calls.append(name)
        return "0.9.1"

    registry.clear_installed_version_cache()
    monkeypatch.setattr(registry, "version", counted)
    try:
        for _ in range(5):
            require_supported_molcryskit()
            unverified_release_warning()
        assert calls == ["molcrys-kit"]
    finally:
        registry.clear_installed_version_cache()


def test_realization_generator_refuses_before_molcryskit_runs(monkeypatch):
    from mat_viewer.operations import disorder_ensemble

    calls = []
    monkeypatch.setattr(
        "mat_viewer.mck_compat.registry.installed_molcryskit_version",
        lambda: "0.11.0",
    )
    monkeypatch.setattr(
        disorder_ensemble,
        "generate_ordered_replicas_from_disordered_sites",
        lambda *args, **kwargs: calls.append((args, kwargs)) or [],
    )
    monkeypatch.setattr(
        disorder_ensemble,
        "confirmed_disorder_sites",
        lambda crystal: calls.append(crystal) or {"site"},
    )
    request = {
        "method": "optimal", "count": 1, "seed": None,
        "coupled": False, "independent_assemblies": False,
    }

    with pytest.raises(MolCrysKitCompatibilityError):
        disorder_ensemble.generate_realizations(
            object(), SimpleNamespace(n_sites=1), request
        )
    assert calls == []


def test_disorder_candidate_preview_refuses_an_unsupported_release(monkeypatch):
    from mat_viewer.operations import disorder_ensemble

    session = EffectSession()
    ref = import_file(session, FIXTURE)
    calls = []
    monkeypatch.setattr(
        "mat_viewer.mck_compat.registry.installed_molcryskit_version",
        lambda: "0.11.0",
    )
    monkeypatch.setattr(
        disorder_ensemble,
        "generate_ordered_replicas_from_disordered_sites",
        lambda *args, **kwargs: calls.append((args, kwargs)) or [],
    )

    with pytest.raises(MolCrysKitCompatibilityError):
        session.preview_disorder_candidates(ref, method="optimal", count=1)
    assert calls == []


def test_out_of_range_release_does_not_rewrite_caller_bond_records(monkeypatch):
    monkeypatch.setattr(
        "mat_viewer.mck_compat.registry.installed_molcryskit_version",
        lambda: "0.11.0",
    )
    molecule = SimpleNamespace(info={"bond_records": ["caller-owned"]})
    crystal = SimpleNamespace(molecules=[molecule])
    bonds = ["caller-bond"]
    inputs = SimpleNamespace(snapshot=SimpleNamespace(bonds=bonds))

    with pytest.raises(MolCrysKitCompatibilityError):
        rewrite_reoriented_bond_records(inputs, crystal, np.eye(3))

    assert molecule.info["bond_records"] == ["caller-owned"]
    assert inputs.snapshot.bonds == ["caller-bond"]


@pytest.mark.filterwarnings("ignore:reorient_crystal omits attached chemistry:UserWarning")
def test_reorient_adapter_rotates_records_and_keeps_caller_vectors():
    from molcrys_kit.operations import reorient_crystal

    session = EffectSession()
    ref = import_file(session, FIXTURE)
    snapshot = session.snapshot(ref)
    before = [np.asarray(bond.vector_A, dtype=float).copy() for bond in snapshot.bonds]
    assert before
    crystal = session.checkout(ref).copy()
    rotated, info = reorient_crystal(crystal, (1, 0, 0), "z", False)
    inputs = SimpleNamespace(snapshot=snapshot)

    rewrite_reoriented_bond_records(
        inputs, rotated, np.asarray(info.rotation_matrix, dtype=float)
    )

    for original, bond in zip(before, snapshot.bonds):
        np.testing.assert_allclose(bond.vector_A, original)
    written = [
        np.asarray(record["vector"], dtype=float)
        for molecule in rotated.molecules
        for record in molecule.info.get("bond_records", [])
    ]
    assert written
    rotation = np.asarray(info.rotation_matrix, dtype=float)
    for vector in before:
        expected = vector @ rotation
        assert any(np.allclose(expected, row, atol=1e-8) for row in written)
