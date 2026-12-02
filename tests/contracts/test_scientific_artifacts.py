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


def test_build_provenance_is_sealed_independently_of_scientific_identity(tmp_path, monkeypatch):
    from mat_viewer.workbench import service

    session = EffectSession()
    ref = session.register(f1_ordered_nonorthogonal(), structure_id="sample")
    board = ScientificWorkbench(session, tmp_path)
    monkeypatch.setattr(service, "implementation", lambda: ("1.0", "build-one"))
    first = board.run("composition", ref)
    monkeypatch.setattr(service, "implementation", lambda: ("1.1", "renderer-only-build"))
    staged = board.stage("composition", ref)
    second = staged.manifest
    assert second["atomaestro_commit"] == "renderer-only-build"
    assert second["manifest_sha256"] != first["manifest_sha256"]
    assert second["artifact_id"] == first["artifact_id"]
    assert board.artifacts.publish(staged) == first
    assert board.run("composition", ref) == first
    assert board.artifacts.read(second["artifact_id"]) == first
    assert [row["artifact_id"] for row in board.artifacts.list()["artifacts"]] == [first["artifact_id"]]


def test_catalog_transaction_rolls_back_and_same_staged_blob_can_publish(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    import sqlite3

    from mat_viewer.app.scientific_jobs import ScientificJobs

    session = EffectSession()
    ref = session.register(f1_ordered_nonorthogonal(), structure_id="sample")
    board = ScientificWorkbench(session, tmp_path)
    staged = board.stage("composition", ref)
    identity = staged.manifest["artifact_id"]
    # Inject a storage failure *after* catalog insertion while indexing the report.
    with board.artifacts._catalog(write=True) as db:
        db.execute("""CREATE TRIGGER fail_cache BEFORE INSERT ON reports BEGIN
                      SELECT RAISE(ABORT, 'cache fault'); END""")
    jobs = ScientificJobs()
    try:
        handle = jobs.submit(lambda _: staged, publish=board.artifacts.publish)
        jobs._jobs[handle["job_id"]].future.result(timeout=10)
        failed = jobs.status(handle["job_id"])
        assert failed["status"] == "failed" and failed["error"] == "cache fault"
        assert board.artifacts.list()["artifacts"] == []
        assert board.artifacts.cached(staged.report_key) is None
        with pytest.raises(KeyError):
            board.artifacts.read(identity)
        with sqlite3.connect(tmp_path / "catalog.sqlite3") as db:
            db.execute("DROP TRIGGER fail_cache")
        with ThreadPoolExecutor(max_workers=3) as pool:
            published = list(pool.map(lambda _: Artifacts(tmp_path).publish(staged), range(3)))
        assert published == [staged.manifest] * 3
        assert [row["artifact_id"] for row in board.artifacts.list()["artifacts"]] == [identity]
        assert board.artifacts.cached(staged.report_key).manifest == staged.manifest
    finally:
        jobs.close()


def test_v1_archive_preserves_original_bytes_id_and_catalog_on_upgrade(tmp_path):
    from mat_viewer.workbench.artifacts import PREVIOUS_SCHEMA, digest, encoded

    session = EffectSession()
    ref = session.register(f1_ordered_nonorthogonal(), structure_id="sample")
    board = ScientificWorkbench(session, tmp_path / "old-store")
    incoming = ScientificWorkbench(session, tmp_path / "source")
    current = incoming.run("composition", ref)
    old = dict(current, schema=PREVIOUS_SCHEMA)
    for field in ("input_kind", "artifact_id", "manifest_sha256", "operand", "requested_parameters", "effective_parameters"):
        old.pop(field, None)
    for source_record in old["inputs"]:
        source_record.pop("input_kind")
    old["artifact_id"] = digest(encoded(old))
    board.artifacts.directory.mkdir()
    legacy = board.artifacts.directory / (old["artifact_id"] + ".zip")
    with ZipFile(legacy, "w") as archive:
        archive.writestr("manifest.json", encoded(old))
        for name in current["files"]:
            archive.writestr(name, incoming.artifacts.member(current, name))
    before = legacy.read_bytes()
    assert board.artifacts.read(old["artifact_id"]) == old
    assert [row["artifact_id"] for row in board.artifacts.list()["artifacts"]] == [old["artifact_id"]]
    newer = board.run("composition", ref)
    assert newer["artifact_id"] != old["artifact_id"]
    assert {row["artifact_id"] for row in board.artifacts.list()["artifacts"]} == {newer["artifact_id"], old["artifact_id"]}
    assert board.artifacts.path(old["artifact_id"]).read_bytes() == before


@pytest.mark.parametrize("invalid", ["status", "version", "data", "seal"])
def test_sealed_archive_is_validated_against_its_result_schema_on_read_and_write(tmp_path, invalid):
    from mat_viewer.workbench.artifacts import digest, encoded

    session = EffectSession()
    ref = session.register(f1_ordered_nonorthogonal(), structure_id="sample")
    source = ScientificWorkbench(session, tmp_path / "source")
    report = source.run("composition", ref)
    store = Artifacts(tmp_path / "invalid")
    metadata = {k: v for k, v in report.items() if k not in {"artifact_id", "manifest_sha256", "files", "schema"}}
    if invalid == "status":
        metadata["status"] = "rejected"  # A successful composition cannot serve as refusal evidence.
    elif invalid == "version":
        metadata["capability_version"] = 1000
    elif invalid == "data":
        metadata["data"] = dict(metadata["data"], n_sites="invalid")
    files = {name: source.artifacts.member(report, name) for name in report["files"]}
    if invalid != "seal":
        with pytest.raises(ValidationError):
            store.put(metadata, files)
        assert store.list()["artifacts"] == []
    body = dict(metadata, schema=report["schema"], files=report["files"])
    identity = digest(encoded({k: v for k, v in body.items() if k not in {"atomaestro_commit", "atomaestro_version"}}))
    body["artifact_id"] = identity
    body["manifest_sha256"] = digest(encoded(body))
    if invalid == "seal":
        body["atomaestro_commit"] = "altered"
    store.directory.mkdir(exist_ok=True)
    with ZipFile(store.directory / (identity + ".zip"), "w") as archive:
        archive.writestr("manifest.json", encoded(body))
        for name, content in files.items():
            archive.writestr(name, content)
    with pytest.raises(ValidationError):
        store.read(identity)


def test_publication_rechecks_its_captured_revision_and_cancellation(tmp_path, monkeypatch):
    from threading import Event

    from mat_viewer.effects.errors import OperationRejected

    session = EffectSession()
    ref = session.register(f1_ordered_nonorthogonal(), structure_id="sample")
    board = ScientificWorkbench(session, tmp_path)
    staged = board.stage("composition", ref)
    session.operate("build_supercell", {"a": 2, "b": 1, "c": 1}, structure_id=ref.id, expected_revision=ref.revision)
    with pytest.raises(RevisionConflict, match="revision changed"):
        board.artifacts.publish(staged)
    assert board.artifacts.list()["artifacts"] == []
    assert board.artifacts.cached(staged.report_key) is None

    stopped = Event()
    write = board.artifacts.stage

    def stop_after_archive(*args, **kwargs):
        result = write(*args, **kwargs)
        stopped.set()
        return result

    monkeypatch.setattr(board.artifacts, "stage", stop_after_archive)
    with pytest.raises(OperationRejected, match="cancelled"):
        board.run("composition", session.current_ref(ref.id), cancelled=stopped.is_set)
    assert board.artifacts.list()["artifacts"] == []
