"""Run an external scientific request and bind it to an already loaded Scene."""

import io
import json
import time
from pathlib import Path
from threading import Event
from zipfile import ZipFile

from flask import Flask

from mat_viewer.api import register_api
from mat_viewer.app import ViewerBackend


def _run_job(client, payload):
    response = client.post("/api/v2/science/jobs", json=payload)
    assert response.status_code == 202, response.get_json()
    url = "/api/v2/science/jobs/" + response.get_json()["job_id"]
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        state = client.get(url).get_json()
        if state["status"] != "running":
            assert state["status"] == "ready", state
            return state["result"]
        time.sleep(.02)
    raise AssertionError("scientific job did not finish")


def test_job_report_binding_explicit_candidate_and_export(tmp_path):
    source = Path(__file__).resolve().parents[1] / "fixtures" / "structures" / "synthetic_nacl.cif"
    local = tmp_path / ".local"
    local.mkdir()
    (local / "catalog.local.json").write_text(json.dumps({
        "structures": {"salt": {"cif_path": str(source), "title": "Salt"}}
    }), encoding="utf-8")
    with ViewerBackend(preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path), names=["salt"]) as backend:
        server = Flask("scientific-reports")
        register_api(type("Dash", (), {"server": server})(), backend)
        client = server.test_client()
        assert client.post("/api/v2/science/jobs", json=[]).get_json()["type"] == "ValidationError"
        unknown = client.post("/api/v2/science/jobs", json={"capability": "missing"})
        assert unknown.status_code == 400 and unknown.get_json()["type"] == "UnsupportedOperation"
        scene = backend.active_scene_id()
        other = backend.duplicate_scene(scene)["id"]
        focus = backend.active_scene_id()
        inactive = scene if focus == other else other
        target = {"scene_id": inactive, "structure_id": "salt", "expected_revision": 1}

        def run(name, **kwargs):
            return _run_job(client, {**target, "capability": name, **kwargs})

        # Pause the real HTTP worker after writing the immutable archive, before publication.
        staged, release = Event(), Event()

        def before_publish(_job):
            staged.set()
            assert release.wait(10)

        jobs = backend.scientific_jobs()
        jobs._publish_gate = before_publish
        catalog = "/api/v2/science/artifacts"
        try:
            queued = client.post("/api/v2/science/jobs", json={**target, "capability": "composition"})
            url = "/api/v2/science/jobs/" + queued.get_json()["job_id"]
            assert staged.wait(10)
            assert client.get(url).get_json()["phase"] == "staged"
            blob, = (local / "scientific-artifacts" / "blobs").glob("*.zip")
            with ZipFile(blob) as archive:
                identity = json.loads(archive.read("manifest.json"))["artifact_id"]
            for suffix in ("", "/export", "/members/inputs/0.json"):
                assert client.get(f"{catalog}/{identity}{suffix}").status_code == 404
            assert client.get(catalog).get_json()["artifacts"] == []
            assert client.delete(url).get_json()["status"] == "cancelled"
        finally:
            jobs._publish_gate = None
            release.set()
        report = run("composition")
        assert report["artifact_id"] == identity and blob.is_file()
        assert [row["artifact_id"] for row in client.get(catalog).get_json()["artifacts"]] == [identity]
        assert report["inputs"][0]["input_kind"] == "revision"
        route = "/api/v2/science/artifacts/" + report["artifact_id"]
        bound = client.post(route + "/bind", json=target)
        assert bound.status_code == 200, bound.get_json()
        assert client.get("/api/v2/state", query_string={"scene_id": inactive}).get_json()["scientific_artifact"] == report["artifact_id"]
        assert backend.active_scene_id() == focus
        assert client.post(route + "/bind", json={**target, "expected_revision": 99}).status_code == 409
        exported = client.get(route + "/export")
        try:
            with ZipFile(io.BytesIO(exported.data)) as archive:
                assert json.loads(archive.read("manifest.json")) == report
        finally:
            exported.close()
        proposed = run("build_supercell", parameters={"a": 2})
        selected = client.post("/api/v2/science/artifacts/" + proposed["artifact_id"] + "/preview", json={"index": 0})
        assert selected.status_code == 200
        checked = run("composition", source_candidate_id=selected.get_json()["candidate_id"])
        assert checked["data"]["n_sites"] == 2 * report["data"]["n_sites"]
        assert checked["inputs"][0]["fingerprint"] == selected.get_json()["fingerprint"]
        assert checked["inputs"][0]["input_kind"] == "candidate"
        assert checked["inputs"][0]["source_artifact"] == {"id": proposed["artifact_id"], "index": 0}
        from mat_viewer.workbench.artifacts import decode_structure_record
        member = checked["inputs"][0]["member"]
        url = "/api/v2/science/artifacts/" + checked["artifact_id"] + "/members/" + member
        record = decode_structure_record(client.get(url).data)
        assert record["fingerprint"] == selected.get_json()["fingerprint"]
        first = client.get("/api/v2/science/artifacts?limit=1").get_json()
        latest = client.get("/api/v2/science/jobs").get_json()["jobs"][0]
        assert latest["phase"] == "published" and latest["status"] == "ready" and latest["capability"] == "composition"
        assert latest["artifact_id"] == checked["artifact_id"] and "result" not in latest
        assert len(first["artifacts"]) == 1 and first["next_cursor"]
        second = client.get("/api/v2/science/artifacts", query_string={"limit": 1, "before": first["next_cursor"]}).get_json()
        assert first["artifacts"][0]["artifact_id"] != second["artifacts"][0]["artifact_id"]
        assert "data" not in first["artifacts"][0]
        assert backend.effect_session().counters.commits == 0


def test_figure_capture_preserves_the_pages_ortep_metadata_with_its_frame(tmp_path):
    from base64 import b64encode
    from PIL import Image
    from mat_viewer.api.v2_science import workbench

    source = Path(__file__).resolve().parents[1] / "fixtures" / "structures" / "synthetic_nacl.cif"
    local = tmp_path / ".local"
    local.mkdir()
    (local / "catalog.local.json").write_text(json.dumps({"structures": {"salt": {"cif_path": str(source)}}}))
    with ViewerBackend(preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path), names=["salt"]) as backend:
        server = Flask("plotly-figure-evidence")
        register_api(type("Dash", (), {"server": server})(), backend)
        client = server.test_client()
        scene = backend.active_scene_id()
        target = {"scene_id": scene, "structure_id": "salt", "expected_revision": 1}
        report = workbench(backend).run("composition", backend.scientific_scene_ref(scene))
        url = "/api/v2/science/artifacts/" + report["artifact_id"]
        assert client.post(url + "/bind", json=target).status_code == 200
        state = backend.get_state(scene)
        png = io.BytesIO()
        Image.new("RGB", (2, 2)).save(png, format="PNG")
        capture = {**target, "render_revision": state["render_revision"], "display_version": state["display_version"],
                   "scene_generation": state["scene_generation"], "camera": {"projection": {"type": "orthographic"}},
                   "png": b64encode(png.getvalue()).decode("ascii")}
        policy = {"mode": "visual_clamped", "probability": 0.5,
                  "largest_eigenvalue_ceiling_A2": {"default": 0.08, "H": 0.025}}
        for fields in ({}, {"captured_ortep_adp": policy}):
            response = client.post(url + "/figure", json={**capture, **fields})
            assert response.status_code == 200, response.get_json()
            with ZipFile(io.BytesIO(response.data)) as package:
                assert json.loads(package.read("manifest.json")) == report
                view = json.loads(package.read("view.json"))
                if fields:
                    assert view["captured_render_metadata"] == {"ortep_adp": policy}
                else:
                    assert "captured_render_metadata" not in view
        assert client.post(url + "/figure", json={
            **capture, "captured_ortep_adp": policy, "render_revision": state["render_revision"] - 1
        }).status_code == 409
        for invalid in (["unbound"], {**policy, "note": "x" * 2048}, {**policy, "probability": 3}):
            assert client.post(url + "/figure", json={**capture, "captured_ortep_adp": invalid}).status_code == 400


def test_construction_uses_a_scene_only_for_missing_inputs(tmp_path):
    fixtures = Path(__file__).resolve().parents[1] / "fixtures"
    local = tmp_path / ".local"
    local.mkdir()
    files = {"salt": fixtures / "structures/synthetic_nacl.cif", "urea": Path("docs/qa/urea-default.cif").resolve()}
    (local / "catalog.local.json").write_text(json.dumps({
        "structures": {name: {"cif_path": str(path), "title": name} for name, path in files.items()}
    }), encoding="utf-8")
    with ViewerBackend(preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path), names=list(files)) as backend:
        server = Flask("construction-source")
        register_api(type("Dash", (), {"server": server})(), backend)
        client = server.test_client()
        scenes = {name: {"scene_id": backend.create_scene(structure=name)["id"],
                         "structure_id": name, "expected_revision": 1} for name in files}
        forward = json.loads((fixtures / "scientific_forward_poses.json").read_text())
        chain = json.loads((fixtures / "scientific_chain_winding.json").read_text())

        def standalone_id(name, recipe):
            payload = {"capability": name, "parameters": recipe}
            results = [_run_job(client, {**payload, "fallback_source": pin}) for pin in scenes.values()]
            assert all(result["status"] == "constructed" and result["inputs"] == [] for result in results)
            assert results[0]["artifact_id"] == results[1]["artifact_id"]
            return results[0]["artifact_id"]

        standalone_id("build_periodic_chains", chain)
        ordered_id = standalone_id("construct_molecular_crystal", forward)
        for name, pin in scenes.items():
            staged = client.post(f"/api/v2/science/artifacts/{ordered_id}/preview", json={"index": 0, "destination": pin})
            assert staged.status_code == 200, staged.get_json()
            assert staged.get_json()["input"]["id"] == name

        urea = scenes["urea"]
        parent = backend.scientific_scene_ref(urea["scene_id"])
        site_id = backend.effect_session().snapshot(parent).sites[0].site_id
        source_template = {**forward, "templates": [{"identifier": "carbonyl", "source_site_id": site_id}],
                           "operations_xyz": ["x,y,z"], "space_group_number": 1}
        source_cell = {k: v for k, v in forward.items() if k != "cell"}
        source_symmetry = {k: v for k, v in forward.items() if k not in {"operations_xyz", "space_group_number"}}
        for recipe in (source_cell, source_symmetry, source_template):
            artifact = _run_job(client, {"capability": "construct_molecular_crystal", "parameters": recipe,
                                         "fallback_source": urea})
            assert artifact["status"] == "constructed", artifact["data"]
            assert artifact["inputs"][0]["ref"] == parent.to_dict()

        pinned = _run_job(client, {"capability": "construct_molecular_crystal", "parameters": forward,
                                   "operand": {"kind": "ConstructionRequest", "source": urea}})
        assert pinned["inputs"][0]["ref"] == parent.to_dict()
        assert pinned["artifact_id"] != ordered_id
