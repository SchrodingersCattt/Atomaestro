"""A tab switch sends only the server requests it needs (issue 411).

Every server callback with ``scene-tabs.value`` as an Input costs one HTTP
request per switch, and each control it fills can fire more. Presentation
gates run in the browser and the four sidebar editors share one request.
"""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from dash import no_update

from mat_viewer.app import create_app
from mat_viewer.app.callbacks_candidates import CANDIDATE_CONTROLS_JS, candidate_controls
from mat_viewer.app.ortep_control_sync import FIXED_RADIUS_GATE_JS
from mat_viewer.app.scene_controls import PERIODIC_OPACITY_GATE_JS
from mat_viewer.app.style_helpers import (
    MINOR_OPACITY_GATE_JS,
    _minor_opacity_control_style,
    _minor_opacity_disabled,
)

# Adding a name here adds one request to every tab switch. Prefer a
# browser callback for presentation, or fold the work into an existing
# writer for the same panel.
TAB_SWITCH_SERVER_CALLBACKS = {
    "capture_state",
    "clear_disorder_rows_on_scene_change",
    "compare",
    "extension_scene_activated",
    "manage_candidates",
    "refresh_fragment_options",
    "refresh_scene_editor_rows",
    "refresh_source_frame_panel",
    "sync_agent_state",
    "sync_view_projection_from_state",
}


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("MATTERVIS_PREWARM", "0")
    viewer = create_app(preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path))
    try:
        yield viewer
    finally:
        viewer.close_extensions()
        viewer.crystal_backend.close()


def _inputs(spec):
    return {(item["id"], item["property"]) for item in spec.get("inputs", [])}


def _outputs(spec):
    outputs = spec["output"]
    return {
        (output.component_id, output.component_property)
        for output in (outputs if isinstance(outputs, list) else [outputs])
    }


def test_tab_switch_server_callbacks_are_budgeted(app):
    listening = {
        spec["callback"].__name__
        for spec in app.callback_map.values()
        if "callback" in spec and ("scene-tabs", "value") in _inputs(spec)
    }
    assert listening == TAB_SWITCH_SERVER_CALLBACKS


def test_one_request_refreshes_every_editor_list(app):
    containers = {
        "atom-groups-rows-container",
        "bond-groups-rows-container",
        "polyhedra-rows-container",
        "transforms-rows-container",
    }
    writers = [
        spec for spec in app.callback_map.values()
        if "callback" in spec and ("scene-tabs", "value") in _inputs(spec)
        and {cid for cid, _ in _outputs(spec)} & containers
    ]
    assert [spec["callback"].__name__ for spec in writers] == ["refresh_scene_editor_rows"]
    assert {cid for cid, _ in _outputs(writers[0])} == containers


def test_presentation_gates_have_no_server_callback(app):
    gates = {
        ("minor-opacity-slider", "disabled"),
        ("minor-opacity-control", "style"),
        ("ortep-radius-input", "disabled"),
        ("periodic-bond-opacity", "disabled"),
        ("disorder-reference", "options"),
        ("disorder-candidate-tools", "hidden"),
        ("disorder-cancel", "disabled"),
        ("polyhedra-controls", "style"),
    }
    server_outputs = set().union(
        *(_outputs(spec) for spec in app.callback_map.values() if "callback" in spec)
    )
    assert not gates & server_outputs


def test_editor_rows_follow_the_selected_scene(app):
    from mat_viewer.app.scene_editor_rows import ROW_CONTAINERS, scene_editor_rows

    backend = app.crystal_backend
    scene_id = backend.active_scene_id()
    rows = scene_editor_rows(backend, scene_id)
    assert len(rows) == len(ROW_CONTAINERS)
    assert all(value is not no_update for value in rows)
    assert scene_editor_rows(backend, "closed-tab") == (no_update,) * len(ROW_CONTAINERS)


JOBS = [
    (None, "a", "source"),
    ({"scene_id": "b", "phase": "ready", "options": [{"label": "C1", "value": "c1"}]}, "a", "c1"),
    ({"scene_id": "a", "phase": "ready", "options": [{"label": "C1", "value": "c1"}]}, "a", "c1"),
    ({"scene_id": "a", "phase": "ready", "options": [{"label": "C1", "value": "c1"}]}, "a", "gone"),
    ({"scene_id": "a", "phase": "generating"}, "a", "source"),
    ({"scene_id": "a", "phase": "outlines", "options": []}, "a", None),
    ({"scene_id": "a", "phase": "committed", "output_scene_id": "b"}, "a", "source"),
]
DISORDER = [None, "opacity", "outline_rings", "major_only"]
ADP_MODES = [None, "fixed_hydrogen_radius", "crystallographic", "hide_hydrogen"]
FADE = [None, [], ["on"], ["other"], ["other", "on"]]


def _run_js(cases):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed to execute the browser callbacks")
    program = r"""
const vm = require('node:vm');
const cases = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const NO = {__no_update__: true};
const sandbox = {window: {dash_clientside: {no_update: NO}}};
vm.createContext(sandbox);
const out = cases.map(([source, args]) => {
  const fn = vm.runInContext('(' + source + ')', sandbox);
  return fn.apply(null, args);
});
process.stdout.write(JSON.stringify(out));
"""
    done = subprocess.run(
        [node, "-e", program], input=json.dumps(cases), capture_output=True,
        text=True, timeout=60, check=True,
    )
    return json.loads(done.stdout)


def _plain(value):
    if value is no_update:
        return {"__no_update__": True}
    if isinstance(value, tuple):
        return [_plain(item) for item in value]
    return value


def test_browser_gates_match_the_python_rules():
    cases, expected = [], []
    for disorder in DISORDER:
        cases.append([MINOR_OPACITY_GATE_JS, [disorder]])
        expected.append([_minor_opacity_disabled(disorder), _minor_opacity_control_style(disorder)])
    for mode in ADP_MODES:
        cases.append([FIXED_RADIUS_GATE_JS, [mode]])
        expected.append(mode != "fixed_hydrogen_radius")
    for selected in FADE:
        cases.append([PERIODIC_OPACITY_GATE_JS, [selected]])
        expected.append("on" not in (selected or []))
    for job, scene_id, reference in JOBS:
        cases.append([CANDIDATE_CONTROLS_JS, [job, scene_id, reference]])
        expected.append(_plain(candidate_controls(job, scene_id, reference)))
    assert _run_js(cases) == expected
