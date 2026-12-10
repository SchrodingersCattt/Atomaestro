"""The bond adapter runs only on the verified MolCrysKit release."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from mat_viewer.effects import EffectSession
from mat_viewer.mck_compat.bonds import rewrite_reoriented_bond_records
from mat_viewer.mck_compat.registry import MolCrysKitCompatibilityError
from mat_viewer.workbench.service import import_file

FIXTURE = (
    Path(__file__).resolve().parents[1] / "fixtures" / "scientific_construction.cif"
)


def test_unverified_release_does_not_rewrite_caller_bond_records(monkeypatch):
    monkeypatch.setattr(
        "mat_viewer.mck_compat.registry.installed_molcryskit_version",
        lambda: "0.9.1",
    )
    molecule = SimpleNamespace(info={"bond_records": ["caller-owned"]})
    crystal = SimpleNamespace(molecules=[molecule])
    bonds = ["caller-bond"]
    inputs = SimpleNamespace(snapshot=SimpleNamespace(bonds=bonds))

    with pytest.raises(MolCrysKitCompatibilityError):
        rewrite_reoriented_bond_records(inputs, crystal, np.eye(3))

    assert molecule.info["bond_records"] == ["caller-owned"]
    assert inputs.snapshot.bonds == ["caller-bond"]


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
