"""Browser acknowledgements must outlive a consumed server snapshot.

Each test invokes the registered callbacks against a real backend. Keeping
the old browser stamp models Dash discarding a response after the server
has already committed its work or consumed the pending broadcast.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from dash import no_update

from mat_viewer.app import ViewerBackend, callbacks_state
from mat_viewer.app.scene_controls import _POLL_CLIENT_CONTROL_INDEX


class _CallbackRegistry:
    def __init__(self):
        self.callbacks = {}

    def callback(self, *args, **kwargs):
        def register(fn):
            self.callbacks[fn.__name__] = fn
            return fn

        return register


def _trigger(monkeypatch, prop_id):
    monkeypatch.setattr(
        callbacks_state,
        "callback_context",
        SimpleNamespace(triggered=[{"prop_id": prop_id}]),
    )


def _controls(response):
    return [response[index] for index in _POLL_CLIENT_CONTROL_INDEX]


def _apply(browser, response):
    stamp, label, controls = browser
    return (
        stamp if response[-4] is no_update else response[-4],
        label if response[0] is no_update else response[0],
        [
            old if new is no_update else new
            for old, new in zip(controls, _controls(response))
        ],
    )


def _poll(sync, scene_id, browser, monkeypatch):
    stamp, label, controls = browser
    _trigger(monkeypatch, "agent-state-poll.n_intervals")
    return sync(1, None, None, scene_id, stamp, label, *controls)


def _assert_settles(sync, scene_id, browser, monkeypatch):
    # A snapshot queued by Restore Defaults may need one last drain after
    # the browser acknowledges the replay. It must then stop writing.
    for _ in range(3):
        response = _poll(sync, scene_id, browser, monkeypatch)
        if all(value is no_update for value in response):
            return
        browser = _apply(browser, response)
    pytest.fail("acknowledged controls kept being republished")


@pytest.fixture
def scene_sync(tmp_path, monkeypatch):
    backend = ViewerBackend(
        preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path)
    )
    try:
        scene_id = backend.active_scene_id()
        backend.pop_pending_state()
        backend.patch_state({"axis_scale": 0.3}, broadcast=False)
        registry = _CallbackRegistry()
        callbacks_state.register_state_callbacks(registry, backend)
        sync = registry.callbacks["sync_agent_state"]
        _trigger(monkeypatch, "scene-tabs.value")
        initial = sync(None, None, None, scene_id)
        browser = initial[-4], initial[0], _controls(initial)
        yield backend, scene_id, registry.callbacks, browser
    finally:
        backend.close()


def test_ortep_control_hydration_preserves_the_figure_revision(scene_sync, monkeypatch):
    backend, scene_id, callbacks, (stamp, _, controls) = scene_sync
    capture = callbacks["capture_state"]
    before = backend.get_state(scene_id)
    assert before["ortep_adp_mode"] is None
    # Poll-control order, not a fixed tail: fade controls follow this selector.
    ortep_adp = _POLL_CLIENT_CONTROL_INDEX.index(25)
    assert controls[ortep_adp] == "fixed_hydrogen_radius"
    _trigger(monkeypatch, "ortep-adp-selector.value")
    hydrated, _, _ = capture(scene_id, *controls, stamp)
    assert hydrated is no_update
    assert backend.get_state(scene_id)["render_revision"] == before["render_revision"]

    controls[ortep_adp] = "crystallographic"
    selected, _, _ = capture(scene_id, *controls, stamp)
    assert selected["ortep_adp_mode"] == "crystallographic"
    assert selected["render_revision"] == before["render_revision"] + 1


@pytest.mark.parametrize(
    "discarded_trigger",
    [
        "scene-tabs.value",
        "agent-state-poll.n_intervals",
        "display-defaults-btn.n_clicks",
    ],
)
def test_discarded_same_scene_response_replays_until_browser_acknowledges(
    scene_sync, monkeypatch, discarded_trigger
):
    backend, scene_id, callbacks, browser = scene_sync
    sync = callbacks["sync_agent_state"]
    backend.patch_state({"axis_scale": 0.2}, broadcast=True)
    _trigger(monkeypatch, discarded_trigger)
    stamp, label, controls = browser
    discarded = sync(1, None, 1, scene_id, stamp, label, *controls)
    expected_scale = backend.get_state(scene_id)["axis_scale"]
    assert discarded[10] == expected_scale
    assert expected_scale != controls[9]

    # Retrying must keep working even after the first response has drained
    # pending_state. Neither response has reached the browser yet.
    for _ in range(2):
        repaired = _poll(sync, scene_id, browser, monkeypatch)
        assert repaired[10] == expected_scale
        assert repaired[-4] != stamp
        assert repaired[-2] is no_update
    _assert_settles(sync, scene_id, _apply(browser, repaired), monkeypatch)


def test_same_scene_server_rename_recovers_a_discarded_response(
    scene_sync, monkeypatch
):
    backend, scene_id, callbacks, browser = scene_sync
    sync = callbacks["sync_agent_state"]
    backend.update_scene(scene_id, {"label": "Renamed on server"})

    for _ in range(2):
        discarded = _poll(sync, scene_id, browser, monkeypatch)
        assert discarded[0] == "Renamed on server"
        assert discarded[-3]["scene_label"] == "Renamed on server"
        assert discarded[-4] != browser[0]
    _assert_settles(sync, scene_id, _apply(browser, discarded), monkeypatch)


def test_unchanged_server_label_keeps_the_browser_rename_draft(
    scene_sync, monkeypatch
):
    backend, scene_id, callbacks, browser = scene_sync
    sync = callbacks["sync_agent_state"]
    stamp, label, controls = browser
    browser = stamp, label + " draft", controls
    backend.patch_state({"axis_scale": 0.2}, broadcast=True)
    response = _poll(sync, scene_id, browser, monkeypatch)
    assert response[0] is no_update
    assert response[10] == 0.2

    browser = _apply(browser, response)
    controls = list(browser[2])
    controls[9] = 0.25
    browser = browser[0], browser[1], controls
    backend.patch_state({"minor_opacity": 0.61}, broadcast=True)
    response = _poll(sync, scene_id, browser, monkeypatch)
    assert response[0] is no_update
    assert response[10] is no_update
    assert response[5] == 0.61


@pytest.mark.parametrize(
    ("draft_index", "draft", "server_patch", "server_output", "server_value"),
    [
        (0, "cluster", {"axis_scale": 0.2}, 10, 0.2),
        (9, 0.25, {"display_mode": "unit_cell"}, 1, "unit_cell"),
    ],
)
def test_unrelated_server_edit_keeps_an_inflight_control(
    scene_sync, monkeypatch, draft_index, draft, server_patch,
    server_output, server_value,
):
    backend, scene_id, callbacks, browser = scene_sync
    stamp, label, controls = browser
    controls = list(controls)
    controls[draft_index] = draft
    browser = stamp, label, controls
    backend.patch_state(server_patch, broadcast=True)
    response = _poll(callbacks["sync_agent_state"], scene_id, browser, monkeypatch)
    # These two drafts use values before the skipped dropdown-option slots.
    assert response[draft_index + 1] is no_update
    assert response[server_output] == server_value


def test_capture_acknowledges_its_control_values_before_the_next_edit(
    scene_sync, monkeypatch
):
    backend, scene_id, callbacks, browser = scene_sync
    stamp, label, controls = browser
    controls = list(controls)
    controls[9] = 0.2
    _trigger(monkeypatch, "axis-scale-slider.value")
    captured = callbacks["capture_state"](scene_id, *controls, stamp)
    assert captured[0]["axis_scale"] == 0.2
    assert isinstance(captured[2], str)

    # The delivered capture response acknowledges .2. A second .25 edit
    # has not committed when an unrelated server opacity update arrives.
    controls[9] = 0.25
    browser = captured[2], label, controls
    backend.patch_state({"minor_opacity": 0.61}, broadcast=True)
    response = _poll(callbacks["sync_agent_state"], scene_id, browser, monkeypatch)
    assert response[10] is no_update
    assert response[5] == 0.61


@pytest.mark.parametrize("edit_scale", [False, True])
def test_delayed_sidebar_capture_keeps_a_newer_rest_edit(
    scene_sync, monkeypatch, edit_scale,
):
    backend, scene_id, callbacks, browser = scene_sync
    backend.patch_state(
        {"display_mode": "unit_cell", "display_options": ["axes", "hydrogens", "unit_cell_box"]},
        scene_id=scene_id, broadcast=True,
    )
    sync = callbacks["sync_agent_state"]
    stamp, label, controls = _apply(browser, _poll(sync, scene_id, browser, monkeypatch))
    rest = backend.patch_state(
        {"display_options": ["unit_cell_box"], "projection": "orthographic"},
        scene_id=scene_id, broadcast=True,
    )
    # Dash echoes all inputs after delivering a previous poll response.
    # A real edit may share that request with acknowledged sidebar values.
    monkeypatch.setattr(callbacks_state, "callback_context", SimpleNamespace(triggered=[
        {"prop_id": control + ".value"}
        for control in ("display-mode-selector", "display-options", "axis-scale-slider")
    ]))
    if edit_scale:
        controls[9] = 0.24
    captured = callbacks["capture_state"](scene_id, *controls, stamp)
    current = backend.get_state(scene_id)
    assert current["display_options"] == ["unit_cell_box"]
    assert current["projection"] == "orthographic"
    if edit_scale:
        assert current["axis_scale"] == 0.24
        assert captured[0]["axis_scale"] == 0.24
    else:
        assert current["render_revision"] == rest["render_revision"]
        assert captured == (no_update, no_update, no_update)

    # Capture publishes no checklist when its browser did not edit it.
    # The outstanding server controls must still reach that browser.
    assert captured[1] is no_update
    browser = stamp if captured[2] is no_update else captured[2], label, controls
    response = _poll(sync, scene_id, browser, monkeypatch)
    assert response[2] == ["unit_cell_box"]
    stamp, _label, controls = _apply(browser, response)
    controls[1] = ["axes", "unit_cell_box"]
    _trigger(monkeypatch, "display-options.value")
    assert callbacks["capture_state"](scene_id, *controls, stamp)[0]["display_options"] == controls[1]


def test_sidebar_edit_only_writes_its_delta_when_a_rest_edit_commits_first(
    scene_sync, monkeypatch,
):
    backend, scene_id, callbacks, (stamp, _label, controls) = scene_sync
    submit = backend.apply_intent

    def commit_after_rest(intent):
        assert intent["payload"] == {"axis_scale": 0.25}
        backend.patch_state({"minor_opacity": 0.61}, scene_id=scene_id, broadcast=True)
        return submit(intent)

    monkeypatch.setattr(backend, "apply_intent", commit_after_rest)
    controls[9] = 0.25
    _trigger(monkeypatch, "axis-scale-slider.value")
    capture = callbacks["capture_state"](scene_id, *controls, stamp)
    assert capture[0]["axis_scale"] == 0.25
    assert capture[0]["minor_opacity"] == 0.61


def test_capture_does_not_acknowledge_an_undelivered_server_label(
    scene_sync, monkeypatch
):
    backend, scene_id, callbacks, browser = scene_sync
    stamp, label, controls = browser
    backend.update_scene(scene_id, {"label": "Renamed before capture"})
    controls = list(controls)
    controls[9] = 0.2
    _trigger(monkeypatch, "axis-scale-slider.value")
    captured = callbacks["capture_state"](scene_id, *controls, stamp)
    assert captured[0]["scene_label"] == "Renamed before capture"

    # Capture only writes the controls acknowledgement and state store.
    # The rename input still shows its old label until sync delivers it.
    browser = captured[2], label, controls
    response = _poll(callbacks["sync_agent_state"], scene_id, browser, monkeypatch)
    assert response[0] == "Renamed before capture"


def test_newer_camera_command_replays_without_writing_the_camera_store(
    scene_sync, monkeypatch
):
    backend, scene_id, callbacks, browser = scene_sync
    old_revision = backend.get_state(scene_id)["camera_revision"]
    backend.camera_action("reset", scene_id=scene_id, broadcast=False)
    assert backend.get_state(scene_id)["camera_revision"] > old_revision
    for _ in range(2):
        response = _poll(callbacks["sync_agent_state"], scene_id, browser, monkeypatch)
        assert response[-3]["camera_revision"] > old_revision
        assert response[-4] != browser[0]
        assert response[-2] is no_update
    _assert_settles(
        callbacks["sync_agent_state"], scene_id, _apply(browser, response), monkeypatch
    )


def test_capture_does_not_acknowledge_an_undelivered_camera_command(
    scene_sync, monkeypatch
):
    backend, scene_id, callbacks, browser = scene_sync
    stamp, label, controls = browser
    old_revision = backend.get_state(scene_id)["camera_revision"]
    backend.camera_action("reset", scene_id=scene_id, broadcast=False)
    controls = list(controls)
    controls[9] = 0.2
    _trigger(monkeypatch, "axis-scale-slider.value")
    captured = callbacks["capture_state"](scene_id, *controls, stamp)
    assert captured[0]["camera_revision"] > old_revision

    # Persisting a sidebar edit did not deliver the outstanding camera
    # command. Poll must still repair that control transaction.
    browser = captured[2], label, controls
    response = _poll(callbacks["sync_agent_state"], scene_id, browser, monkeypatch)
    assert response[-3]["camera_revision"] > old_revision
    assert response[-4] != captured[2]
    assert response[-2] is no_update


def test_camera_revision_leaves_an_inflight_unit_cell_uncheck(
    scene_sync, monkeypatch
):
    """A newer camera revision does not put the server checklist back.

    The merged Camera WebGL log shows the unit-cell checkbox wait and the
    Dash request times. It has no callback body and no gesture stamp, so
    it does not show this poll writing the previous checklist. Here the
    server still has ``unit_cell_box``, the browser has already dropped
    it, and the next poll acknowledges a newer ``camera_revision``. The
    checklist output stays put.
    """
    from mat_viewer.app.camera_helpers import _persist_relayout_camera

    backend, scene_id, callbacks, browser = scene_sync
    backend.patch_state(
        {
            "display_mode": "unit_cell",
            "display_options": ["hydrogens", "unit_cell_box"],
        },
        scene_id=scene_id,
        broadcast=False,
    )
    sync = callbacks["sync_agent_state"]
    response = _poll(sync, scene_id, browser, monkeypatch)
    browser = _apply(browser, response)
    stamp, label, controls = browser
    assert "unit_cell_box" in list(controls[1])
    controls = list(controls)
    controls[1] = [item for item in controls[1] if item != "unit_cell_box"]
    browser = stamp, label, controls
    state = backend.get_state(scene_id)
    before = int(state.get("camera_revision") or 0)
    stored = _persist_relayout_camera(
        backend,
        {
            "scene_id": scene_id,
            "scene_generation": state.get("scene_generation"),
            "camera_revision": before,
            "relayout": {
                "scene.camera": {
                    "eye": {"x": 0.0, "y": 0.0, "z": 50.0},
                    "center": {"x": 20.0, "y": 20.0, "z": 20.0},
                    "up": {"x": 0.0, "y": 0.0, "z": 1.0},
                    "projection": {"type": "orthographic"},
                }
            },
        },
        None,
        now=0.0,
        last_commit=0.0,
        min_interval_s=0.0,
    )
    assert stored is not None
    after = int(backend.get_state(scene_id).get("camera_revision") or 0)
    if after == before:
        backend.apply_intent(
            {
                "type": "set_camera",
                "scene_id": scene_id,
                "payload": {"camera_revision": before + 1},
                "expected_scene_generation": state.get("scene_generation"),
                "expected_camera_revision": before,
            }
        )
        after = int(backend.get_state(scene_id).get("camera_revision") or 0)
    assert after > before
    response = _poll(sync, scene_id, browser, monkeypatch)
    assert response[-4] is not no_update
    assert f'"camera_revision": {after}' in response[-4]
    assert response[2] is no_update
    assert "unit_cell_box" in backend.get_state(scene_id)["display_options"]


def test_capture_does_not_acknowledge_a_server_edit_after_its_commit(
    scene_sync, monkeypatch
):
    backend, scene_id, callbacks, browser = scene_sync
    stamp, label, controls = browser
    controls = list(controls)
    controls[9] = 0.2
    apply_intent = backend.apply_intent

    def commit_then_server_edit(payload):
        result = apply_intent(payload)
        backend.patch_state({"axis_scale": 0.24}, broadcast=True)
        return result

    monkeypatch.setattr(backend, "apply_intent", commit_then_server_edit)
    _trigger(monkeypatch, "axis-scale-slider.value")
    captured = callbacks["capture_state"](scene_id, *controls, stamp)
    assert backend.get_state(scene_id)["axis_scale"] == 0.24

    # The browser's .2 capture response did not apply the later .24 server
    # edit to its slider. That later value still needs a sync response.
    browser = captured[2], label, controls
    for _ in range(2):
        response = _poll(callbacks["sync_agent_state"], scene_id, browser, monkeypatch)
        assert response[10] == 0.24


@pytest.mark.parametrize("sidebar_is_for_selected_scene", [True, False])
def test_click_merged_with_a_tab_change_is_saved_only_from_that_scenes_sidebar(
    scene_sync, monkeypatch, sidebar_is_for_selected_scene,
):
    # Dash holds capture_state while a sync is pending, so a checkbox click
    # can arrive in the same request as the earlier tab change.
    backend, previous_id, callbacks, previous = scene_sync
    scene_id = backend.create_scene(label="second")["id"]
    _trigger(monkeypatch, "scene-tabs.value")
    response = callbacks["sync_agent_state"](None, None, None, scene_id)
    stamp = response[-4] if sidebar_is_for_selected_scene else previous[0]
    controls = _controls(response)
    checklist = _POLL_CLIENT_CONTROL_INDEX.index(2)
    assert "axes" in controls[checklist]
    controls[checklist] = [item for item in controls[checklist] if item != "axes"]
    monkeypatch.setattr(
        callbacks_state,
        "callback_context",
        SimpleNamespace(triggered=[
            {"prop_id": "scene-tabs.value"},
            {"prop_id": "display-options.value"},
        ]),
    )
    callbacks["capture_state"](scene_id, *controls, stamp)
    saved = "axes" not in backend.get_state(scene_id)["display_options"]
    assert saved is sidebar_is_for_selected_scene
    assert "axes" in backend.get_state(previous_id)["display_options"]


def test_poll_keeps_an_uncaptured_click_when_the_server_changes_the_checklist(
    scene_sync, monkeypatch,
):
    # Dash holds capture_state while this poll runs, so the server has not
    # seen the click. An external mode change adds the cell boundary.
    backend, scene_id, callbacks, (stamp, label, controls) = scene_sync
    checklist = _POLL_CLIENT_CONTROL_INDEX.index(2)
    assert "axes" in controls[checklist]
    assert "unit_cell_box" not in controls[checklist]
    controls = list(controls)
    controls[checklist] = [item for item in controls[checklist] if item != "axes"]
    backend.patch_state({"display_mode": "unit_cell", "show_unit_cell": True}, broadcast=True)

    response = _poll(callbacks["sync_agent_state"], scene_id, (stamp, label, controls), monkeypatch)
    shown = _controls(response)[checklist]
    assert "unit_cell_box" in shown and "axes" not in shown

    stamp, label, controls = _apply((stamp, label, controls), response)
    _trigger(monkeypatch, "display-options.value")
    callbacks["capture_state"](scene_id, *controls, stamp)
    stored = backend.get_state(scene_id)["display_options"]
    assert "unit_cell_box" in stored and "axes" not in stored


def test_repeated_tab_sync_keeps_an_uncaptured_click(scene_sync, monkeypatch):
    backend, scene_id, callbacks, (stamp, label, controls) = scene_sync
    checklist = _POLL_CLIENT_CONTROL_INDEX.index(2)
    controls = list(controls)
    assert "axes" in controls[checklist]
    controls[checklist] = [item for item in controls[checklist] if item != "axes"]
    _trigger(monkeypatch, "scene-tabs.value")
    response = callbacks["sync_agent_state"](
        None, None, None, scene_id, stamp, label, *controls
    )
    assert response[2] is no_update
