"""A tab switch sends only the server requests it needs (issue 411).

Every server callback with ``scene-tabs.value`` as an Input costs one HTTP
request per switch, and each control it fills can fire more. Presentation
gates run in the browser.

The editor and BFDH callbacks keep the tab as an Input on purpose. Dash
drops an in-flight response when the same callback is requested again, so
the switch cancels an edit or analysis still running for the old tab. A
separate writer for their rows would let that late response land on the new
tab, and a following edit could write the old scene's rows into it.
"""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from dash import no_update

from _layout_helpers import find_component
from mat_viewer.app import create_app
from mat_viewer.app.callbacks_candidates import CANDIDATE_CONTROLS_JS, candidate_controls
from mat_viewer.app.ortep_control_sync import FIXED_RADIUS_GATE_JS
from mat_viewer.app.scene_controls import PERIODIC_OPACITY_GATE_JS
from mat_viewer.app.style_helpers import (
    MINOR_OPACITY_GATE_JS,
    _minor_opacity_control_style,
    _minor_opacity_disabled,
)
from mat_viewer.render.ortep_policy import ADP_MODES

# Adding a name here adds one request to every tab switch. Prefer a
# browser callback for presentation. Removing one of the ``manage_*`` or
# ``run_bfdh_analysis`` entries loses the cancellation described above.
TAB_SWITCH_SERVER_CALLBACKS = {
    "capture_state",
    "clear_disorder_rows_on_scene_change",
    "compare",
    "extension_scene_activated",
    "manage_atom_groups",
    "manage_bond_groups",
    "manage_candidates",
    "manage_polyhedra",
    "manage_transforms",
    "refresh_fragment_options",
    "refresh_source_frame_panel",
    # The status bar and atom list follow the tab directly; waiting for
    # agent-state-store would add a full graph round trip to the switch.
    "refresh_workbench_status",
    "run_bfdh_analysis",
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


def test_disorder_restore_does_not_echo_unchanged_inputs(app):
    from mat_viewer.app import callbacks_disorder

    class _Registry:
        def __init__(self):
            self.callbacks = {}

        def callback(self, *args, **kwargs):
            def decorate(fn):
                self.callbacks[fn.__name__] = fn
                return fn
            return decorate

        def clientside_callback(self, *args, **kwargs):
            return None

    backend = app.crystal_backend
    scene_id = backend.active_scene_id()
    backend.commit_patch(
        {"disorder_resolve": {"method": "random", "count": 3, "seed": 7}},
        scene_id=scene_id, broadcast=False,
    )
    registry = _Registry()
    callbacks_disorder.register_disorder_callbacks(registry, backend)
    restore = registry.callbacks["clear_disorder_rows_on_scene_change"]
    other = {"scene_id": "elsewhere", "replicas": []}
    assert restore(scene_id, other, "random", 3, 7)[2:] == (no_update,) * 3
    assert restore(scene_id, other, "enumerate", 3, None)[2:] == ("random", no_update, 7)


JOBS = [
    (None, "a", "source"),
    ({"scene_id": "b", "phase": "ready", "options": [{"label": "C1", "value": "c1"}]}, "a", "c1"),
    ({"scene_id": "a", "phase": "ready", "options": [{"label": "C1", "value": "c1"}]}, "a", "c1"),
    ({"scene_id": "a", "phase": "ready", "options": [{"label": "C1", "value": "c1"}]}, "a", "gone"),
    ({"scene_id": "a", "phase": "generating"}, "a", "source"),
    ({"scene_id": "a", "phase": "outlines", "options": []}, "a", None),
    ({"scene_id": "a", "phase": "committed", "output_scene_id": "b"}, "a", "source"),
]
def _option_values(layout, component_id):
    return [row["value"] for row in find_component(layout, component_id).options]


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


def test_browser_gates_match_the_python_rules(app):
    # Cases come from the mounted controls, so renaming an option the
    # browser gates compare against fails here instead of silently.
    layout = app.layout()
    disorder_modes = _option_values(layout, "disorder-selector")
    adp_modes = _option_values(layout, "ortep-adp-selector")
    fade_values = _option_values(layout, "fade-periodic-bonds")
    assert "opacity" in disorder_modes
    assert set(adp_modes) == set(ADP_MODES)
    assert fade_values == ["on"]
    cases, expected = [], []
    for disorder in [None, *disorder_modes]:
        cases.append([MINOR_OPACITY_GATE_JS, [disorder]])
        expected.append([_minor_opacity_disabled(disorder), _minor_opacity_control_style(disorder)])
    for mode in [None, *adp_modes]:
        cases.append([FIXED_RADIUS_GATE_JS, [mode]])
        expected.append(mode != "fixed_hydrogen_radius")
    for selected in [None, [], fade_values]:
        cases.append([PERIODIC_OPACITY_GATE_JS, [selected]])
        expected.append("on" not in (selected or []))
    for job, scene_id, reference in JOBS:
        cases.append([CANDIDATE_CONTROLS_JS, [job, scene_id, reference]])
        expected.append(_plain(candidate_controls(job, scene_id, reference)))
    assert _run_js(cases) == expected
