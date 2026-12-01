"""A result layer selects one local disorder condition on top of a scientific revision."""

import json
import time
from pathlib import Path

import pytest
from flask import Flask

from mat_viewer.api import register_api
from mat_viewer.app import ViewerBackend
from mat_viewer.effects.errors import ValidationError
from mat_viewer.workbench.layers import overlays_for_report


def test_conditional_networks_cannot_share_a_display_layer():
    segments = [
        {"id": f"contact-{i}", "kind": "corner", "network_index": i,
         "start_A": [0, 0, 0], "end_A": [i + 1, 0, 0]} for i in range(2)
    ]
    report = {"capability": "polyhedron_network", "artifact_id": "sha",
              "data": {"networks": [{}, {}], "segments": segments}}

    def selected(**options):
        layers = overlays_for_report(report, **options)
        return [link["metadata"]["contact_id"] for layer in layers for link in layer["arrows"]]

    assert selected() == ["contact-0"]
    assert selected(network_index=1, kinds=["corner"]) == ["contact-1"]
    assert selected(selected="contact-1") == ["contact-1"]
    assert selected(network_index=0, kinds=["face"]) == []
    for options in ({"network_index": True}, {"network_index": 2}, {"kinds": "corner"},
                    {"network_index": 0, "selected": "contact-1"}):
        with pytest.raises(ValidationError):
            selected(**options)


def test_rest_job_selects_and_hides_a_pi_contact_without_another_scientific_run(tmp_path):
    fixture = Path(__file__).resolve().parents[1] / "fixtures" / "scientific_contacts.cif"
    folder = tmp_path / ".local"
    folder.mkdir()
    (folder / "catalog.local.json").write_text(
        json.dumps({"structures": {"source": {"cif_path": str(fixture), "title": "source"}}}),
        encoding="utf-8",
    )
    with ViewerBackend(preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path), names=["source"]) as backend:
        server = Flask("contact-workbench")
        register_api(type("Dash", (), {"server": server})(), backend)
        client = server.test_client()
        target = {"scene_id": backend.active_scene_id(), "structure_id": "source", "expected_revision": 1}
        prefix = "/api/v2/science"
        handle = client.post(prefix + "/jobs", json={**target, "capability": "interactions"})
        assert handle.status_code == 202, handle.get_json()
        deadline = time.monotonic() + 20
        job_path = prefix + "/jobs/" + handle.get_json()["job_id"]
        while time.monotonic() < deadline:
            job = client.get(job_path).get_json()
            if job["status"] != "running":
                break
            time.sleep(0.02)
        assert job["status"] == "ready", job
        artifact = job["result"]
        bind_url = prefix + "/artifacts/" + artifact["artifact_id"] + "/bind"
        pi = next(row for row in artifact["data"]["contacts"] if row["kind"] == "pi_stacking")
        response = client.post(bind_url, json={**target, "kinds": ["face_centered_parallel"]})
        assert response.status_code == 200, response.get_json()
        layers = backend.get_state(target["scene_id"])["vector_overlays"]
        assert [v["metadata"]["contact_id"] for layer in layers for v in layer["arrows"]] == [pi["id"]]
        assert client.post(bind_url, json={**target, "visible": False}).status_code == 200
        assert backend.get_state(target["scene_id"])["vector_overlays"] == []
        assert backend.effect_session().current_ref("source").revision == 1
        assert client.get(job_path).get_json()["result"] == artifact
