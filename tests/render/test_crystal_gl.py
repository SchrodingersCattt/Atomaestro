"""Standalone WebGL embedding and isolation from the Dash workbench."""

import json
from types import SimpleNamespace

from flask import Flask

from mat_viewer.render import webgl


def test_fragment_is_self_contained_and_safe():
    scenes = [{"name": "</script><img src=x>", "id": "a"}]
    markup = webgl.webgl_html(scenes, "a", full_html=False)
    assert "<img" not in markup
    assert "<!doctype" not in markup
    assert "drawElementsInstanced" in markup
    assert "<script src" not in markup
    # A re-attached element must be able to schedule frames again.
    assert "anim=raf=0" in markup
    assert (
        json.loads(markup.split('application/json">')[1].split("</script>")[0])[
            "scenes"
        ]
        == scenes
    )


def test_ortep_scene_without_adps_falls_back_to_spheres():
    atom = {"elem": "C", "label": "C1", "cart": [0.0, 0.0, 0.0]}
    backend = SimpleNamespace(
        get_state=lambda key: {"style": "ortep", "structure": "s", "display_options": []},
        scene_for_state=lambda state: {"draw_atoms": [atom], "bonds": []},
        style_for_state=lambda state, scene=None: {},
        get_camera=lambda key: {"eye": {"x": 0, "y": 0, "z": 2}},
    )
    model = webgl.viewport_model(backend, "a")
    assert model["ellipsoids"] is False
    assert model["atoms"][0][6] is None


def test_viewport_and_workbench_have_independent_routes(monkeypatch):
    server = Flask(__name__)
    backend = SimpleNamespace(
        scene_options=lambda: [{"id": "a"}], active_scene_id=lambda: "a"
    )
    monkeypatch.setattr(webgl, "viewport_model", lambda backend, key: {"id": key})
    webgl.install_viewport(SimpleNamespace(server=server), backend)
    client = server.test_client()
    assert b"<crystal-gl workbench>" in client.get("/").data
    assert b"<crystal-gl>" in client.get("/viewer.html").data
    assert client.get("/?workbench=1").status_code == 404
    assert client.get("/api/v2/state").status_code == 404
