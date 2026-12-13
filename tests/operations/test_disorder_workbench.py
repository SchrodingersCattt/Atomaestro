"""Retained disorder siblings across public APIs, cancellation and session reload."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from threading import Event

import numpy as np
import pytest
from flask import Flask
from molcrys_kit.analysis.disorder import generate_ordered_replicas_from_disordered_sites
from molcrys_kit.io import read_mol_crystal

from mat_viewer.agent import load_structure
from mat_viewer.api import register_api
from mat_viewer.app import ViewerBackend
from mat_viewer.app.scientific_jobs import ScientificJobs
from mat_viewer.effects import EffectSession
from mat_viewer.effects.errors import OperationRejected, RevisionConflict
from mat_viewer.effects.persistence import load_session, save_session
from mat_viewer.operations.disorder import resolve_disorder_with_crystals
from mat_viewer.structure.inspect import inspect_payload


pytestmark = pytest.mark.filterwarnings("ignore::UserWarning")
SOURCE = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_scope_disorder.cif"


def _finish(read):
    end = time.monotonic() + 20
    while time.monotonic() < end:
        payload = read()
        if payload["status"] != "running":
            return payload
        time.sleep(.01)
    pytest.fail("candidate generation did not finish")


@pytest.mark.filterwarnings("ignore:Setting the shape on a NumPy array has been deprecated:DeprecationWarning")
def test_independent_imports_replay_parent_candidate_and_cif(tmp_path):
    renamed = tmp_path / "uploaded-as.cif"
    renamed.write_bytes(SOURCE.read_bytes())
    digest = hashlib.sha256(SOURCE.read_bytes()).hexdigest()
    def imported(path):
        bundle = load_structure(path).frames[0].bundle
        session = EffectSession()
        ref = session.register(bundle.crystal, structure_id=path.stem, provenance={"source_sha256": digest})
        return session, ref

    first, parent = imported(SOURCE)
    other, renamed_parent = imported(renamed)
    before = first.snapshot(parent).to_dict()
    # A blank random seed returns the actual draw seed for subsequent replay.
    candidates = first.preview_disorder_candidates(parent, method="random", count=4)
    replay = other.preview_disorder_candidates(renamed_parent, method="random", count=4, seed=candidates["seed"])
    assert candidates["source_sha256"] == digest == replay["source_sha256"]
    assert candidates["input_fingerprint"] == replay["input_fingerprint"]
    rows, repeated = candidates["candidates"], replay["candidates"]
    assert len(rows) == len(repeated) == 4
    assert [(r["realization_id"], r["fingerprint"]) for r in rows] == [
        (r["realization_id"], r["fingerprint"]) for r in repeated
    ]
    assert {r["candidate_id"] for r in rows}.isdisjoint(r["candidate_id"] for r in repeated)
    expected = generate_ordered_replicas_from_disordered_sites(
        crystal=first.checkout(parent), generate_count=4, method="random",
        random_seed=candidates["seed"], return_kept_indices=True,
    )
    assert [r["kept_indices"] for r in rows] == [list(kept) for _, kept in expected]
    selected = rows[1]
    preview = first.candidate_snapshot(selected["candidate_id"])["snapshot"]
    assert preview["fingerprint"] == selected["fingerprint"]
    expected_sites = expected[1][0].get_site_records()
    assert [(s["site_id"], s["occupancy"]) for s in preview["sites"]] == [
        (s.site_id, s.occupancy) for s in expected_sites
    ]
    assert [b["right_image_shift"] for b in preview["bonds"]] == [
        list(b.right_image_shift) for b in expected[1][0].get_bond_records()
    ]
    first.cancel(rows[0]["candidate_id"])
    assert first.snapshot(parent).to_dict() == before
    assert first.counters.commits == 0
    result = first.commit_candidate(selected["candidate_id"], expected_revision=1, request_id="selected")
    assert result.fingerprint == selected["fingerprint"]
    with pytest.raises(RevisionConflict):
        first.commit_candidate(rows[2]["candidate_id"], expected_revision=1)
    assert first.counters.commits == 1
    original_export = first.export_scientific_revision(result.output_ref)
    save_session(first, str(tmp_path / "session.json"))
    reopened = load_session(str(tmp_path / "session.json"))
    # A second worker can flush an adopted session before its own commit.
    # Preserve the restored chemistry projection on that second persistence.
    save_session(reopened, str(tmp_path / "session.json"))
    exported = load_session(str(tmp_path / "session.json")).export_scientific_revision(result.output_ref)
    assert exported == original_export
    manifest = exported["provenance"]
    assert manifest["candidate_id"] == selected["candidate_id"]
    assert manifest["input_fingerprint"] == before["fingerprint"]
    assert manifest["realization_id"] == selected["realization_id"]
    assert manifest["source_sha256"] == digest
    assert manifest["parent"] == parent.to_dict()
    assert manifest["seed"] == candidates["seed"]
    assert manifest["cif_sha256"] == hashlib.sha256(exported["cif"].encode("utf-8")).hexdigest()
    reconstructed = read_mol_crystal(cif_text=exported["cif"])
    assert np.allclose(reconstructed.lattice, first.checkout(result.output_ref).lattice)
    assert len(reconstructed.get_site_records()) == len(expected_sites)


def test_unconfirmed_partial_occupancy_is_preserved_by_inspect_and_resolve(tmp_path):
    path = tmp_path / "partial.cif"
    path.write_text("""data_partial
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
""", encoding="utf-8")
    loaded = load_structure(path)
    inspected = inspect_payload(loaded)
    assert inspected["structure"]["has_disorder"]
    assert inspected["structure"]["partial_occupancy_sites"] == 1
    assert inspected["structure"]["confirmed_disorder_sites"] == 0
    bundle = loaded.frames[0].bundle
    resolved = resolve_disorder_with_crystals(bundle, method="optimal", count=1)
    assert resolved == ([], {})
    # An empty list is also what a failed solve returns; check the status.
    assert resolved[0].status == "no_disorder"
    session = EffectSession()
    ref = session.register(bundle.crystal, structure_id="partial")
    response = session.preview_disorder_candidates(ref, method="optimal", count=1)
    assert response["candidates"] == []
    assert response["warnings"][-1]["category"] == "NoExclusiveSites"
    assert response["resolution"] == "no_disorder"
    assert session.snapshot(ref).sites[0].occupancy == .5


def test_api_and_local_submission_share_candidates_and_idempotent_commit(tmp_path):
    folder = tmp_path / ".local"
    folder.mkdir()
    (folder / "catalog.local.json").write_text(
        json.dumps({"structures": {"source": {"cif_path": str(SOURCE), "title": "source"}}}),
        encoding="utf-8",
    )
    with ViewerBackend(preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path), names=["source"]) as backend:
        server = Flask("disorder-workbench")
        register_api(type("Dash", (), {"server": server})(), backend)
        client = server.test_client()
        backend._upload_sync_mode = True
        uploaded = backend.add_uploaded_file_bytes(SOURCE.read_bytes(), "renamed.cif")
        # Simulate a loaded bundle predating the canonical loader's SHA field.
        uploaded.source_sha256 = None
        scene = backend.upload_scene_id(uploaded)
        target = dict(scene_id=scene, structure_id=uploaded.name, expected_revision=1, count=2)
        root = "/api/v2/operate/disorder-candidates"
        submitted = client.post(root, json=target)
        assert submitted.status_code == 202, submitted.get_json()
        job_path = root + "/" + submitted.get_json()["job_id"]
        api = _finish(lambda: client.get(job_path).get_json())
        assert api["status"] == "ready", api
        assert api["result"]["source_sha256"] == hashlib.sha256(SOURCE.read_bytes()).hexdigest()
        local_handle = backend.start_disorder_candidates(**target)
        local = _finish(lambda: backend.disorder_candidate_job(local_handle["job_id"]))["result"]
        actual = api["result"]["candidates"][1]
        assert actual["fingerprint"] == local["candidates"][1]["fingerprint"]
        assert actual["realization_id"] == local["candidates"][1]["realization_id"]
        assert backend.effect_session().counters.commits == 0
        backend.cancel_disorder_candidates(local_handle["job_id"])
        assert client.get("/api/v2/operate/candidates/" + local["candidates"][1]["candidate_id"]).status_code == 404
        assert backend.active_scene_id() == scene
        commit = dict(candidate_id=actual["candidate_id"], expected_revision=1, scene_id=scene, request_id="chosen")
        first = client.post("/api/v2/operate/commit", json=commit)
        assert first.status_code == 200, first.get_json()
        assert first.get_json()["fingerprint"] == actual["fingerprint"]
        assert client.post("/api/v2/operate/commit", json=commit).get_json()["idempotent_replay"]
        sibling = api["result"]["candidates"][0]
        assert client.post("/api/v2/operate/commit", json={**commit, "candidate_id": sibling["candidate_id"],
                                                           "request_id": "another"}).status_code == 409
        assert client.delete(job_path).get_json()["status"] == "cancelled"
        export = client.get("/api/v2/export/revision", query_string={"structure_id": uploaded.name, "revision": 2})
        assert export.status_code == 200
        assert export.get_json()["provenance"]["fingerprint"] == actual["fingerprint"]
        assert backend.effect_session().counters.commits == 1
        assert client.post(root, json=target).status_code == 409


def test_science_jobs_cancel_inflight_and_refuse_queue_overflow():
    jobs = ScientificJobs(max_jobs=1)
    running, finish, discarded = Event(), Event(), Event()
    def work(cancelled):
        running.set()
        assert finish.wait(5)
        assert cancelled()
        return {"value": 1}
    try:
        handle = jobs.submit(work, discard=lambda result: discarded.set())
        assert running.wait(5)
        with pytest.raises(OperationRejected, match="queue is full"):
            jobs.submit(work)
        assert jobs.cancel(handle["job_id"])["status"] == "cancelled"
        finish.set()
        assert discarded.wait(5)
        assert "result" not in jobs.status(handle["job_id"])
    finally:
        finish.set()
        jobs.close()
