"""Disorder generation has one home, and assembly can replay a frozen archive."""

import json
from pathlib import Path
import subprocess
import sys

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
@pytest.mark.parametrize("method", ["enumerate", "random"])
def test_assembly_replays_a_frozen_ensemble_without_regenerating(tmp_path, monkeypatch, method):
    session = EffectSession()
    parent = import_file(session, FIXTURES / "synthetic_disordered_cation.cif")
    board = ScientificWorkbench(session, tmp_path / "artifacts")
    archive = board.run("disorder_candidates", parent, {"method": method, "count": 2})
    assert archive["requested_parameters"] == {"method": method, "count": 2}
    seed = archive["effective_parameters"]["seed"]
    assert seed == archive["data"]["effective_seed"]
    if method == "random":
        assert type(seed) is int
    ordered = [row["evidence"]["realization_id"] for row in reversed(archive["data"]["members"])]
    params = {**archive["effective_parameters"], "scaling": [2, 1, 1], "realization_ids": ordered}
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


def test_random_archive_requires_a_consistent_effective_recipe():
    from mat_viewer.effects.errors import ValidationError
    from mat_viewer.workbench.replica_assembly import Generation

    options = Generation(method="random")
    manifest = {
        "status": "constructed", "requested_parameters": {"method": "random"},
        "effective_parameters": {**options.model_dump(), "seed": 0}, "data": {"effective_seed": 0},
    }
    options.validate_archived_recipe(manifest)
    with pytest.raises(ValidationError, match="incomplete"):
        options.validate_archived_recipe({**manifest, "effective_parameters": None})
    with pytest.raises(ValidationError, match="reported seed"):
        options.validate_archived_recipe({**manifest, "data": {"effective_seed": 1}})
    with pytest.raises(ValidationError, match="requires its effective seed"):
        options.validate_archived_recipe({**manifest, "effective_parameters": options.model_dump()})


def test_cli_replays_an_auto_seeded_archive_in_another_process(tmp_path):
    source = FIXTURES / "synthetic_disordered_cation.cif"
    repository = tmp_path / "repository"

    def run(name, parameters):
        result = subprocess.run([
            sys.executable, "-m", "mat_viewer", "science", name, str(source),
            "--repository", str(repository), "--params-json", json.dumps(parameters), "--json",
        ], capture_output=True, text=True, check=True)
        return json.loads(result.stdout)

    archive = run("disorder_candidates", {"method": "random", "count": 2})
    identity = archive["data"]["members"][0]["evidence"]["realization_id"]
    assembled = run("assemble_replica_supercell", {
        "ensemble_artifact_id": archive["artifact_id"], "scaling": [1, 1, 1], "realization_ids": [identity],
    })
    assert assembled["status"] == "constructed", assembled["data"]
    assert assembled["effective_parameters"]["seed"] == archive["data"]["effective_seed"]
    assert assembled["effective_parameters"]["method"] == "random"


@pytest.mark.filterwarnings("ignore:Structure contains disorder:UserWarning")
@pytest.mark.filterwarnings("ignore:Setting the shape on a NumPy array has been deprecated:DeprecationWarning")
def test_v1_random_archive_replays_with_its_generated_seed(tmp_path, monkeypatch):
    from zipfile import ZipFile
    from mat_viewer.workbench.artifacts import digest, encoded

    session = EffectSession()
    ref = import_file(session, FIXTURES / "synthetic_disordered_cation.cif")
    current = ScientificWorkbench(session, tmp_path / "current")
    artifact = current.run("disorder_candidates", ref, {"method": "random", "count": 1})

    # Reproduce the former archive layout and hash: the old request contains a
    # null seed and the generated seed lives exclusively in its result.
    legacy = {key: value for key, value in artifact.items() if key not in {
        "operand", "requested_parameters", "effective_parameters", "artifact_id", "manifest_sha256",
    }}
    legacy["schema"] = "atomaestro.scientific-artifact/v1"
    legacy["capability_version"] = 1
    assert legacy["parameters"]["seed"] is None
    legacy_id = digest(encoded(legacy))
    repository = tmp_path / "legacy"
    repository.mkdir()
    with ZipFile(repository / (legacy_id + ".zip"), "w") as archive:
        archive.writestr("manifest.json", encoded({**legacy, "artifact_id": legacy_id}))
        for name in legacy["files"]:
            archive.writestr(name, current.artifacts.member(artifact, name))

    def no_generation(*args):
        pytest.fail("an archived realization must come from its frozen member")

    monkeypatch.setattr("mat_viewer.workbench.replica_assembly.generate_realizations", no_generation)
    restored = ScientificWorkbench(session, repository)
    ids = [artifact["data"]["members"][0]["evidence"]["realization_id"]]
    result = restored.run("assemble_replica_supercell", ref, {
        **legacy["parameters"], "seed": legacy["data"]["effective_seed"],
        "ensemble_artifact_id": legacy_id, "scaling": [1, 1, 1], "realization_ids": ids,
    })
    assert result["status"] == "constructed", result["data"]
    assert restored.artifacts.read(legacy_id)["artifact_id"] == legacy_id
