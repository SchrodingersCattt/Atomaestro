import json
from zipfile import ZipFile

import pytest

from effect_builders import f1_ordered_nonorthogonal
from mat_viewer.effects import EffectSession
from mat_viewer.effects.errors import RevisionConflict, ValidationError
from mat_viewer.workbench.artifacts import Artifacts
from mat_viewer.workbench.service import ScientificWorkbench


def test_analysis_archive_is_immutable_reproducible_and_independent_of_scenes(tmp_path):
    session = EffectSession()
    ref = session.register(f1_ordered_nonorthogonal(), structure_id="sample")
    board = ScientificWorkbench(session, tmp_path)
    report = board.run("composition", ref)
    assert report["atomaestro_version"] and report["capability_version"] == 1
    assert report["data"]["n_sites"] == session.snapshot(ref).n_sites
    assert report == board.run("composition", ref)
    assert report == Artifacts(tmp_path).read(report["artifact_id"])
    independent = ScientificWorkbench(session, tmp_path / "second-client")
    regenerated = independent.run("composition", ref)
    assert independent.artifacts.path(regenerated["artifact_id"]).read_bytes() == board.artifacts.path(report["artifact_id"]).read_bytes()
    with ZipFile(board.artifacts.path(report["artifact_id"])) as archive:
        assert json.loads(archive.read("manifest.json")) == report
    assert session.current_ref("sample") == ref
    with pytest.raises(ValueError):
        board.run("composition", ref, {"unknown": True})
    with pytest.raises(ValidationError):
        board.preview(report["artifact_id"], 0)
    session.operate("build_supercell", {"a": 2, "b": 1, "c": 1}, structure_id="sample", expected_revision=1)
    assert board.run("composition", ref) == report
    with pytest.raises(RevisionConflict):
        board.run("composition", ref, expected_heads=[ref])
    assert board.artifacts.read(report["artifact_id"]) == report


@pytest.mark.parametrize("name", ["../escape", "/external", "manifest.json", "C:/external"])
def test_invalid_companion_is_refused_before_publication(tmp_path, name):
    output = tmp_path / "artifacts"
    with pytest.raises(ValidationError):
        Artifacts(output).put({}, {name: b"x"})
    assert not output.exists()


def test_archived_supercell_stages_one_output_and_keeps_source_until_commit(tmp_path):
    from mat_viewer.workbench.service import import_file
    from pathlib import Path

    session = EffectSession()
    source = Path(__file__).resolve().parents[1] / "fixtures" / "structures" / "synthetic_nacl.cif"
    ref = import_file(session, source)
    board = ScientificWorkbench(session, tmp_path)
    artifact = board.run("build_supercell", ref, {"a": 2})
    assert artifact["kind"] == "Structure"
    assert artifact["data"]["n_sites"] == 2 * session.snapshot(ref).n_sites
    preview = board.preview(artifact["artifact_id"], 0)
    assert session.current_ref(ref.id) == ref
    result = session.commit_candidate(preview.candidate_id, expected_revision=ref.revision)
    assert result.output_ref.revision == 2
    assert session.snapshot(result.output_ref).n_sites == artifact["data"]["n_sites"]
    assert dict(session.snapshot(result.output_ref).provenance)["artifact_id"] == artifact["artifact_id"]


@pytest.mark.parametrize("parameters", [{"layers": 50_001}, {"min_thickness": 1.e7}])
def test_slab_budget_is_checked_on_the_requested_miller_plane(tmp_path, parameters):
    session = EffectSession()
    parent = session.register(f1_ordered_nonorthogonal(), structure_id="source")
    with pytest.raises(ValueError, match="50,000"):
        ScientificWorkbench(session, tmp_path).run("build_slab", parent, {"miller": [1, 1, 0], **parameters})
    assert session.current_ref("source") == parent


def test_previous_effect_session_verifies_bonds_and_replays_request(tmp_path):
    from mat_viewer.effects.persistence import load_session, session_to_payload
    from mat_viewer.effects.refs import StructureRef
    from mat_viewer.effects.snapshot import snapshot_from_crystal

    session = EffectSession()
    parent = session.register(f1_ordered_nonorthogonal(), structure_id="previous")
    committed = session.operate("build_supercell", {"a": 2, "b": 1, "c": 1}, structure_id=parent.id,
                                expected_revision=1, request_id="repeatable")
    legacy = session_to_payload(session)
    legacy["schema"] = "mattervis.effects/v1"
    for revision in next(iter(legacy["structures"].values()))["revisions"]:
        ref = StructureRef(parent.id, revision["revision"])
        old = snapshot_from_crystal(session.checkout(ref), ref=ref, _legacy_bonds=True)
        revision["fingerprint"] = old.fingerprint
        if ref == committed.output_ref:
            next(iter(legacy["requests"].values()))["fingerprint"] = old.fingerprint
    path = tmp_path / "previous.json"
    path.write_text(json.dumps(legacy), encoding="utf-8")
    restored = load_session(str(path))
    replay = restored.operate("build_supercell", {"a": 2, "b": 1, "c": 1}, structure_id=parent.id,
                              expected_revision=1, request_id="repeatable")
    assert replay.idempotent_replay
    assert replay.fingerprint == committed.fingerprint
