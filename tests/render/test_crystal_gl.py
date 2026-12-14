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
    assert (
        json.loads(markup.split('application/json">')[1].split("</script>")[0])[
            "scenes"
        ]
        == scenes
    )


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
