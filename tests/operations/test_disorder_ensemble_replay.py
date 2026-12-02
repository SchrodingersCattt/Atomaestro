"""Disorder generation has one home, and assembly can replay a frozen archive."""

from pathlib import Path

import numpy as np
import pytest

from mat_viewer.effects import EffectSession
from mat_viewer.effects.disorder_candidates import disorder_request as effect_request
from mat_viewer.effects.disorder_candidates import generate_realizations as effect_generate
from mat_viewer.effects.native_io import read_structure_member
from mat_viewer.operations.disorder_ensemble import disorder_request, generate_realizations
from mat_viewer.workbench.artifact_projection import artifact_views
from mat_viewer.workbench.service import ScientificWorkbench, import_file


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_session_preview_and_workbench_share_the_ensemble_generator():
    assert generate_realizations is effect_generate
    assert disorder_request is effect_request


@pytest.mark.filterwarnings("ignore:Structure contains disorder:UserWarning")
@pytest.mark.filterwarnings(
    "ignore:Setting the shape on a NumPy array has been deprecated:DeprecationWarning"
)
def test_assembly_replays_a_frozen_ensemble_without_regenerating(tmp_path, monkeypatch):
    session = EffectSession()
    parent = import_file(session, FIXTURES / "synthetic_disordered_cation.cif")
    board = ScientificWorkbench(session, tmp_path / "artifacts")
    archive = board.run("disorder_candidates", parent, {"method": "enumerate", "count": 2})
    ordered = [row["evidence"]["realization_id"] for row in reversed(archive["data"]["members"])]
    params = {"scaling": [2, 1, 1], "count": 2, "realization_ids": ordered}
    live = board.run("assemble_replica_supercell", parent, params)
    assert live["status"] == "constructed"

    def boom(*args, **kwargs):
        raise AssertionError("frozen assembly regenerated the ensemble")

    monkeypatch.setattr("mat_viewer.workbench.replica_assembly.generate_realizations", boom)
    frozen = board.run(
        "assemble_replica_supercell",
        parent,
        {**params, "ensemble_artifact_id": archive["artifact_id"]},
    )
    assert frozen["status"] == "constructed"
    fresh = ScientificWorkbench(EffectSession(), tmp_path / "artifacts")
    manifest = fresh.artifacts.read(frozen["artifact_id"])
    crystal, _record = read_structure_member(
        fresh.artifacts.member(manifest, manifest["structures"][0]["member"])
    )
    original = session.checkout_candidate(board.preview(live["artifact_id"], 0).candidate_id)
    np.testing.assert_allclose(crystal.to_ase().positions, original.to_ase().positions)
    view = artifact_views(fresh, archive["artifact_id"], index=0, cancel=lambda: False)
    assert view["panels"] and view["panels"][0]["png_sha256"]
    mismatched = board.run(
        "assemble_replica_supercell",
        parent,
        {**params, "count": 3, "ensemble_artifact_id": archive["artifact_id"]},
    )
    assert mismatched["status"] == "rejected"
