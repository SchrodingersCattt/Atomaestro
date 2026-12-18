"""A state poll must not outrun a tab switch or an edit it did not see.

Sidebar drafts that are already in the poll request stay put (#229). The
cases here are the ones that request cannot see: the browser has since
selected another scene, or it has bumped its interaction generation. The
poll then has to leave controls, ``agent-state-store``, and the filled-scene
guard alone. A different browser's poll is unaffected.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from dash import Output, no_update

from mat_viewer.app import ViewerBackend, callbacks_state
from mat_viewer.app.scene_controls import (
    _POLL_CLIENT_CONTROL_INDEX,
    _SWITCH_ALWAYS_SENT_SELECTIONS,
    _scene_control_values,
)


class _CallbackRegistry:
    def __init__(self):
        self.callbacks = {}

    def callback(self, *args, **kwargs):
        def register(fn):
            self.callbacks[fn.__name__] = fn
            return fn

        return register


def _sidebar(state):
    values = _scene_control_values(state)
    return [values[index] for index in _POLL_CLIENT_CONTROL_INDEX]


def _trigger(monkeypatch, prop_id):
    monkeypatch.setattr(
        callbacks_state,
        "callback_context",
        SimpleNamespace(triggered=[{"prop_id": prop_id}]),
    )


def _sync(tmp_path, monkeypatch):
    backend = ViewerBackend(
        preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path)
    )
    registry = _CallbackRegistry()
    callbacks_state.register_state_callbacks(registry, backend)
    return backend, registry.callbacks["sync_agent_state"]


def test_poll_for_the_scene_just_left_does_not_publish(tmp_path, monkeypatch):
    backend, sync = _sync(tmp_path, monkeypatch)
    try:
        first = backend.active_scene_id()
        second = backend.create_scene(
            structure=backend.get_state()["structure"], label="Second scene"
        )["id"]
        backend.pop_pending_state()
        sidebar = _sidebar(backend.get_state(first))
        _trigger(monkeypatch, "scene-tabs.value")
        switched = sync(
            None, None, None, second, None, None, *sidebar, 1, "browser-a"
        )
        assert switched[-1]["scene_id"] == second
        assert backend.active_scene_id() == second

        # The page has left ``first``, but that scene is still the one an
        # external edit can broadcast. Pending is only queued for the active
        # scene, so point the server back without changing the browser note.
        backend.set_active_scene(first, broadcast=False)
        backend.patch_state({"axis_scale": 0.2}, scene_id=first, broadcast=True)
        assert backend.peek_pending_state()["scene_id"] == first
        _trigger(monkeypatch, "agent-state-poll.n_intervals")
        stale = sync(1, None, None, first, None, None, *sidebar, 1, "browser-a")
        assert all(value is no_update for value in stale)
        assert backend.peek_pending_state()["scene_id"] == first

        # The other page is still on the first scene. Its poll publishes.
        other = _sidebar(backend.get_state(first))
        published = sync(
            2, None, None, first, None, None, *other, 0, "browser-b"
        )
        assert published[10] == 0.2
        assert published[-3]["scene_id"] == first
        assert published[-2] is no_update
    finally:
        backend.close()


def test_older_edit_generation_does_not_rewrite_state(tmp_path, monkeypatch):
    backend, sync = _sync(tmp_path, monkeypatch)
    try:
        scene_id = backend.active_scene_id()
        backend.pop_pending_state()
        backend.patch_state({"axis_scale": 1.4}, broadcast=True)
        state = backend.get_state(scene_id)
        stamp = callbacks_state._scene_controls_stamp(state)
        sidebar = _sidebar(state)
        sidebar[0] = "cluster"
        registry_epoch = callbacks_state.register_state_callbacks
        # ``register_state_callbacks`` already ran; call the recorder directly.
        remember = None
        probe = _CallbackRegistry()
        registry_epoch(probe, backend)
        remember = probe.callbacks["remember_interaction_epoch"]
        assert remember(5, "browser-edit") is no_update

        _trigger(monkeypatch, "agent-state-poll.n_intervals")
        stale = sync(
            1, None, None, scene_id, stamp, None, *sidebar, 4, "browser-edit"
        )
        assert all(value is no_update for value in stale)
        assert backend.get_state(scene_id)["display_mode"] != "cluster"

        current = sync(
            2, None, None, scene_id, stamp, None, *sidebar, 5, "browser-edit"
        )
        assert current[1] is no_update
        assert current[10] == 1.4
        assert current[-3]["axis_scale"] == 1.4
        assert current[-3]["display_mode"] != "cluster"
        assert current[-2] is no_update
    finally:
        backend.close()


def test_capture_records_an_edit_ahead_of_an_older_poll(tmp_path, monkeypatch):
    backend, sync = _sync(tmp_path, monkeypatch)
    try:
        scene_id = backend.active_scene_id()
        backend.pop_pending_state()
        state = backend.get_state(scene_id)
        sidebar = _sidebar(state)
        stamp = callbacks_state._scene_controls_stamp(state)
        probe = _CallbackRegistry()
        callbacks_state.register_state_callbacks(probe, backend)
        _trigger(monkeypatch, "axis-scale-slider.value")
        probe.callbacks["capture_state"](
            scene_id,
            *sidebar,
            stamp,
            interaction_epoch=3,
            client_id="browser-capture",
        )
        _trigger(monkeypatch, "agent-state-poll.n_intervals")
        stale = sync(
            1, None, None, scene_id, stamp, None, *sidebar, 2, "browser-capture"
        )
        assert all(value is no_update for value in stale)
    finally:
        backend.close()


def test_stale_poll_restores_pending_it_already_took(tmp_path, monkeypatch):
    backend, sync = _sync(tmp_path, monkeypatch)
    try:
        scene_id = backend.active_scene_id()
        backend.pop_pending_state()
        backend.patch_state({"axis_scale": 0.7}, broadcast=True)
        sidebar = _sidebar(backend.get_state(scene_id))
        real_claim = callbacks_state.claim_poll_publish

        def claim_after_a_newer_edit(client_id, scene_id, epoch, filled, *, supplied):
            callbacks_state.note_interaction_epoch(client_id, 9)
            return real_claim(
                client_id, scene_id, epoch, filled, supplied=supplied
            )

        monkeypatch.setattr(
            callbacks_state, "claim_poll_publish", claim_after_a_newer_edit
        )
        _trigger(monkeypatch, "agent-state-poll.n_intervals")
        stale = sync(
            1, None, None, scene_id, None, None, *sidebar, 1, "browser-restore"
        )
        assert all(value is no_update for value in stale)
        assert backend.peek_pending_state()["axis_scale"] == 0.7

        newer = {"scene_id": scene_id, "axis_scale": 0.9}
        with backend._lock:
            backend.pending_state = dict(newer)
        callbacks_state._restore_pending_if_absent(
            backend, {"scene_id": scene_id, "axis_scale": 0.1}
        )
        assert backend.peek_pending_state()["axis_scale"] == 0.9
    finally:
        backend.close()


def test_poll_fence_installs_before_dash_mounts_its_identity_stores():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed to execute the frontend regression")

    script = Path(__file__).resolve().parents[2] / "frontend" / "assets" / "poll_fence.js"
    program = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs'), vm = require('node:vm');
let mounted = false, interval, cleared;
const writes = [];
const sandbox = {
  document: {addEventListener() {}, getElementById: id => mounted && ['ui-interaction-sink','viewer-root'].includes(id)},
  dash_clientside: {set_props(id, props) {assert.ok(mounted); writes.push([id, props.data]);}},
  fetch() {}, setTimeout() {},
  setInterval(fn) {interval = fn; return 1;}, clearInterval(id) {cleared = id;},
};
sandbox.window = sandbox;
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);
assert.ok(sandbox.fetch.__mvPollFence);
interval();
assert.deepEqual(writes, []);
sandbox.MatterVisPollFence.noteInteraction('scene-a');
Promise.resolve().then(() => {
  assert.deepEqual(writes, []);
  mounted = true;
  interval();
  assert.deepEqual(writes, [['ui-client-id', sandbox.__mvClientId], ['ui-interaction-epoch', 1]]);
  assert.equal(cleared, 1);
}).catch(e => {console.error(e); process.exitCode = 1;});
"""
    result = subprocess.run([node, "-e", program, str(script)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_a_dropped_poll_snapshot_is_delivered_by_the_next_poll(tmp_path, monkeypatch):
    """The page dropped a poll after the server took its queued snapshot.

    The control stamp did not advance, so the next poll re-reads the
    selected scene and delivers the same values.
    """
    backend, sync = _sync(tmp_path, monkeypatch)
    try:
        scene_id = backend.active_scene_id()
        backend.pop_pending_state()
        state = backend.get_state(scene_id)
        stamp = callbacks_state._scene_controls_stamp(state)
        sidebar = _sidebar(state)
        backend.patch_state({"axis_scale": 0.3}, scene_id=scene_id, broadcast=True)
        _trigger(monkeypatch, "agent-state-poll.n_intervals")
        # A first-paint poll (no stamp yet) takes the queued snapshot.
        taken = sync(1, None, None, scene_id, None, None, *sidebar, 0, "browser-replay")
        assert taken[10] == 0.3
        assert backend.peek_pending_state(scene_id) is None
        # The browser blanked that response; it still sends the old stamp.
        again = sync(2, None, None, scene_id, stamp, None, *sidebar, 0, "browser-replay")
        assert again[10] == 0.3
        assert again[-3]["axis_scale"] == 0.3
    finally:
        backend.close()


def test_poll_fence_drops_a_response_after_the_browser_moves():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed to execute the frontend regression")

    script = Path(__file__).resolve().parents[2] / "frontend" / "assets" / "poll_fence.js"
    program = r"""
const fs = require("node:fs");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const document = {addEventListener() {}, readyState: "complete"};
const payload = {
  multi: true,
  response: {"agent-state-store": {data: {scene_id: "scene-a"}}},
  sideUpdate: {"scene-tab-rename-input": {value: "old"}},
};
const sandbox = {
  console, JSON, Math, Number, Object, String, Boolean, Array, Promise,
  document,
  setTimeout() {},
  setInterval() { return 0; },
  clearInterval() {},
  Headers: function () { this.delete = function () {}; },
  Response: function (body) { this.body = body; },
  __mvUiEpoch: 2,
  __mvSelectedSceneId: "scene-a",
};
sandbox.window = sandbox;
sandbox.fetch = function () {
  return Promise.resolve({
    status: 200,
    statusText: "OK",
    headers: {},
    clone() { return this; },
    json() {
      sandbox.__mvUiEpoch = 5;
      return Promise.resolve(JSON.parse(JSON.stringify(payload)));
    },
  });
};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), sandbox);
const fence = sandbox.MatterVisPollFence;
const pollBody = JSON.stringify({
  output: [
    {id: "scene-tab-rename-input", property: "value"},
    {id: "agent-state-store", property: "data"},
  ],
  changedPropIds: ["agent-state-poll.n_intervals"],
});
const tracked = fence.requestFence(pollBody, {epoch: 2, scene: "scene-a"});
assert.equal(
  JSON.stringify(tracked),
  JSON.stringify({epoch: 2, scene: "scene-a", unacked: 0})
);
assert.equal(fence.requestFence(JSON.stringify({
  output: "agent-state-store scene-tab-rename-input",
  changedPropIds: ["agent-state-poll.n_intervals", "scene-tabs.value"],
}), {epoch: 2, scene: "scene-a"}), null);
assert.equal(fence.responseIsStale(tracked, {epoch: 2, scene: "scene-a"}), false);
assert.equal(fence.responseIsStale(tracked, {epoch: 3, scene: "scene-a"}), true);
assert.equal(fence.responseIsStale(tracked, {epoch: 2, scene: "scene-b"}), true);
const blank = fence.blankPollPayload(payload);
assert.equal(JSON.stringify(blank.response), "{}");
assert.equal(JSON.stringify(blank.sideUpdate), "{}");
assert.equal(payload.response["agent-state-store"].data.scene_id, "scene-a");
sandbox.fetch("/_dash-update-component", {body: pollBody}).then(function (response) {
  const dropped = JSON.parse(response.body);
  assert.equal(JSON.stringify(dropped.response), "{}");
  process.exit(0);
}).catch(function (error) {
  console.error(error);
  process.exit(1);
});
setTimeout(function () {
  console.error("poll fence did not drop the late response");
  process.exit(1);
}, 1000);
"""
    completed = subprocess.run(
        ["node", "-e", program, str(script)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr + completed.stdout


def test_poll_fence_drops_a_snapshot_for_another_scene():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed to execute the frontend regression")

    script = Path(__file__).resolve().parents[2] / "frontend" / "assets" / "poll_fence.js"
    program = r"""
const fs = require("node:fs");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const document = {addEventListener() {}, readyState: "complete"};
const foreign = {
  multi: true,
  response: {"agent-state-store": {data: {scene_id: "scene-a", axis_scale: 1}}},
};
const current = {
  multi: true,
  response: {"agent-state-store": {data: {scene_id: "scene-b", axis_scale: 2}}},
};
const sandbox = {
  console, JSON, Math, Number, Object, String, Boolean, Array, Promise,
  document,
  setTimeout() {},
  setInterval() { return 0; },
  clearInterval() {},
  Headers: function () { this.delete = function () {}; },
  Response: function (body) { this.body = body; },
  __mvUiEpoch: 4,
  __mvSelectedSceneId: "scene-b",
};
sandbox.window = sandbox;
let answer = foreign;
sandbox.fetch = function () {
  return Promise.resolve({
    status: 200,
    statusText: "OK",
    headers: {},
    clone() { return this; },
    json() { return Promise.resolve(JSON.parse(JSON.stringify(answer))); },
  });
};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), sandbox);
const fence = sandbox.MatterVisPollFence;
const pollBody = JSON.stringify({
  output: [
    {id: "scene-tab-rename-input", property: "value"},
    {id: "agent-state-store", property: "data"},
  ],
  changedPropIds: ["agent-state-poll.n_intervals"],
});
const tracked = fence.requestFence(pollBody, {epoch: 4, scene: "scene-b", unacked: 0});
assert.equal(fence.pollPayloadIsForeign(tracked, foreign, {scene: "scene-b"}), true);
assert.equal(fence.pollPayloadIsForeign(tracked, current, {scene: "scene-b"}), false);
assert.equal(fence.responseIsStale(tracked, {epoch: 4, scene: "scene-b", unacked: 0}), false);
sandbox.fetch("/_dash-update-component", {body: pollBody}).then(function (response) {
  const dropped = JSON.parse(response.body);
  assert.equal(JSON.stringify(dropped.response), "{}");
  answer = current;
  return sandbox.fetch("/_dash-update-component", {body: pollBody});
}).then(function (response) {
  return response.json();
}).then(function (kept) {
  assert.equal(kept.response["agent-state-store"].data.scene_id, "scene-b");
  process.exit(0);
}).catch(function (error) {
  console.error(error);
  process.exit(1);
});
setTimeout(function () {
  console.error("poll fence did not classify the foreign snapshot");
  process.exit(1);
}, 1000);
"""
    completed = subprocess.run(
        ["node", "-e", program, str(script)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr + completed.stdout


def test_poll_fence_drops_a_response_while_an_edit_is_unacked():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed to execute the frontend regression")

    script = Path(__file__).resolve().parents[2] / "frontend" / "assets" / "poll_fence.js"
    program = r"""
const fs = require("node:fs");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const document = {addEventListener() {}, readyState: "complete"};
const payload = {
  multi: true,
  response: {"agent-state-store": {data: {scene_id: "scene-a", axis_scale: 1}}},
};
const sandbox = {
  console, JSON, Math, Number, Object, String, Boolean, Array, Promise,
  document,
  setTimeout() {},
  setInterval() { return 0; },
  clearInterval() {},
  Headers: function () { this.delete = function () {}; },
  Response: function (body) { this.body = body; },
  __mvUiEpoch: 4,
  __mvSelectedSceneId: "scene-a",
  __mvUnackedEpoch: 4,
  __mvUserWrites: 0,
};
sandbox.window = sandbox;
sandbox.fetch = function () {
  return Promise.resolve({
    status: 200,
    statusText: "OK",
    headers: {},
    clone() { return this; },
    json() { return Promise.resolve(JSON.parse(JSON.stringify(payload))); },
    body: JSON.stringify(payload),
  });
};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), sandbox);
const pollBody = JSON.stringify({
  output: [
    {id: "scene-tab-rename-input", property: "value"},
    {id: "agent-state-store", property: "data"},
  ],
  changedPropIds: ["agent-state-poll.n_intervals"],
});
const editBody = JSON.stringify({
  output: "agent-state-store.data",
  changedPropIds: ["axis-scale-slider.value"],
});
sandbox.fetch("/_dash-update-component", {body: pollBody}).then(function (response) {
  const dropped = JSON.parse(response.body);
  assert.equal(JSON.stringify(dropped.response), "{}");
  return sandbox.fetch("/_dash-update-component", {body: editBody});
}).then(function () {
  assert.equal(sandbox.__mvUnackedEpoch, 0);
  assert.equal(sandbox.__mvUserWrites, 0);
  return sandbox.fetch("/_dash-update-component", {body: pollBody});
}).then(function (response) {
  const kept = JSON.parse(response.body);
  assert.equal(kept.response["agent-state-store"].data.axis_scale, 1);
  process.exit(0);
}).catch(function (error) {
  console.error(error);
  process.exit(1);
});
setTimeout(function () {
  console.error("poll fence did not settle the unacked edit");
  process.exit(1);
}, 1000);
"""
    completed = subprocess.run(
        ["node", "-e", program, str(script)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr + completed.stdout


def test_poll_fence_epoch_zero_write_releases_later_polls():
    """The first Dash callback runs at generation 0.

    Counting it without a matching release left every later edit's fence
    shut, so state polls stopped updating the projection radio and the
    controls stamp.
    """
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed to execute the frontend regression")

    script = Path(__file__).resolve().parents[2] / "frontend" / "assets" / "poll_fence.js"
    program = r"""
const fs = require("node:fs");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const document = {addEventListener() {}, readyState: "complete"};
const payload = {
  multi: true,
  response: {"agent-state-store": {data: {scene_id: "scene-a", axis_scale: 1}}},
};
const sandbox = {
  console, JSON, Math, Number, Object, String, Boolean, Array, Promise,
  document,
  setTimeout() {},
  setInterval() { return 0; },
  clearInterval() {},
  Headers: function () { this.delete = function () {}; },
  Response: function (body) { this.body = body; },
  __mvUiEpoch: 0,
  __mvSelectedSceneId: "scene-a",
  __mvUnackedEpoch: 0,
  __mvUserWrites: 0,
};
sandbox.window = sandbox;
sandbox.fetch = function () {
  return Promise.resolve({
    status: 200,
    statusText: "OK",
    headers: {},
    clone() { return this; },
    json() { return Promise.resolve(JSON.parse(JSON.stringify(payload))); },
    body: JSON.stringify(payload),
  });
};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), sandbox);
const pollBody = JSON.stringify({
  output: [
    {id: "scene-tab-rename-input", property: "value"},
    {id: "agent-state-store", property: "data"},
  ],
  changedPropIds: ["agent-state-poll.n_intervals"],
});
const identityBody = JSON.stringify({
  output: "ui-interaction-sink.children",
  changedPropIds: ["ui-interaction-epoch.data"],
});
const editBody = JSON.stringify({
  output: "agent-state-store.data",
  changedPropIds: ["view-projection.value"],
});
sandbox.fetch("/_dash-update-component", {body: identityBody}).then(function () {
  assert.equal(sandbox.__mvUserWrites, 0);
  sandbox.__mvUiEpoch = 1;
  sandbox.__mvUnackedEpoch = 1;
  return sandbox.fetch("/_dash-update-component", {body: pollBody});
}).then(function (response) {
  assert.equal(JSON.stringify(JSON.parse(response.body).response), "{}");
  return sandbox.fetch("/_dash-update-component", {body: editBody});
}).then(function () {
  assert.equal(sandbox.__mvUserWrites, 0);
  assert.equal(sandbox.__mvUnackedEpoch, 0);
  return sandbox.fetch("/_dash-update-component", {body: pollBody});
}).then(function (response) {
  const kept = JSON.parse(response.body);
  assert.equal(kept.response["agent-state-store"].data.axis_scale, 1);
  process.exit(0);
}).catch(function (error) {
  console.error(error);
  process.exit(1);
});
setTimeout(function () {
  console.error("epoch 0 write did not release the poll fence");
  process.exit(1);
}, 1000);
"""
    completed = subprocess.run(
        ["node", "-e", program, str(script)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr + completed.stdout


def test_poll_fence_tab_click_bumps_before_the_response():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed to execute the frontend regression")
    script = Path(__file__).resolve().parents[2] / "frontend" / "assets" / "poll_fence.js"
    program = r"""
const fs = require("node:fs");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const listeners = [];
const document = {
  addEventListener(name, fn, capture) { listeners.push({name, fn, capture}); },
  readyState: "complete",
};
const sandbox = {
  console, JSON, Math, Number, Object, String, Boolean, Array,
  document, setTimeout() {}, setInterval() { return 0; }, clearInterval() {},
  Promise,
};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), sandbox);
const pointer = listeners.find((item) => item.name === "pointerdown" && item.capture);
assert.ok(pointer, "pointerdown must be observed before Dash handles the click");
const button = {
  id: JSON.stringify({type: "tab-select", scene_id: "scene-b"}),
  closest(selector) {
    if (selector === ".tab-select") return this;
    if (selector === "#rightclick-target-fallback") return null;
    return null;
  },
};
sandbox.__mvUiEpoch = 1;
sandbox.__mvSelectedSceneId = "scene-a";
pointer.fn({isTrusted: true, target: button});
assert.equal(sandbox.__mvUiEpoch, 2);
assert.equal(sandbox.__mvSelectedSceneId, "scene-b");
"""
    completed = subprocess.run(
        ["node", "-e", program, str(script)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr + completed.stdout


def test_scene_sync_applies_at_its_epoch_and_drops_after_a_later_edit():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed to execute the frontend regression")

    script = Path(__file__).resolve().parents[2] / "frontend" / "assets" / "poll_fence.js"
    program = r"""
const fs = require("node:fs");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const syncBody = JSON.stringify({
  output: [
    {id: "material-selector", property: "value"},
    {id: "agent-state-store", property: "data"},
  ],
  changedPropIds: ["scene-tabs.value"],
});
const payload = {
  response: {"material-selector": {value: "mesh"}},
  sideUpdate: {"style-selector": {value: "ball_stick"}},
};
let bumpEpoch = false;
function responseFor(jsonBody) {
  return {
    status: 200,
    statusText: "OK",
    headers: {},
    clone() { return this; },
    json() {
      if (bumpEpoch) sandbox.__mvUiEpoch = 5;
      return Promise.resolve(JSON.parse(JSON.stringify(jsonBody)));
    },
  };
}
const sandbox = {
  console, JSON, Math, Number, Object, String, Boolean, Array, Promise,
  document: {addEventListener() {}, readyState: "complete"},
  setTimeout() {},
  setInterval() { return 0; },
  clearInterval() {},
  Headers: function () { this.delete = function () {}; },
  Response: function (body) { this.body = body; },
  __mvUiEpoch: 4,
  __mvUnackedEpoch: 4,
  __mvSelectedSceneId: "scene-b",
};
sandbox.window = sandbox;
sandbox.fetch = function () { return Promise.resolve(responseFor(payload)); };
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), sandbox);
const fence = sandbox.MatterVisPollFence;
const tracked = fence.sceneSyncFence(syncBody, {epoch: 4, scene: "scene-a"});
assert.equal(tracked.kind, "scene-sync");
assert.equal(tracked.epoch, 4);
assert.equal(fence.requestFence(syncBody, {epoch: 4, scene: "scene-a"}), null);
assert.equal(
  fence.responseIsStale(tracked, {epoch: 4, scene: "scene-b", unacked: 4}),
  false,
  "the tab click's own unacked flag must not drop its sync"
);
assert.equal(
  fence.responseIsStale(tracked, {epoch: 5, scene: "scene-b", unacked: 0}),
  true
);
function read(response) {
  if (typeof response.body === "string") return Promise.resolve(JSON.parse(response.body));
  return response.json();
}
sandbox.fetch("/_dash-update-component", {body: syncBody}).then(function (response) {
  return read(response).then(function (kept) {
    assert.equal(kept.response["material-selector"].value, "mesh");
    assert.equal(payload.response["material-selector"].value, "mesh");
    bumpEpoch = true;
    return sandbox.fetch("/_dash-update-component", {body: syncBody});
  }).then(function (response) {
    return read(response);
  }).then(function (dropped) {
    assert.equal(JSON.stringify(dropped.response), "{}");
    assert.equal(JSON.stringify(dropped.sideUpdate), "{}");
    assert.equal(payload.response["material-selector"].value, "mesh");
    process.exit(0);
  });
}).catch(function (error) {
  console.error(error);
  process.exit(1);
});
setTimeout(function () {
  console.error("scene sync fence did not settle");
  process.exit(1);
}, 1000);
"""
    completed = subprocess.run(
        ["node", "-e", program, str(script)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr + completed.stdout


def test_poll_fence_drops_controls_from_a_response_that_predates_the_click():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed to execute the frontend regression")
    script = Path(__file__).resolve().parents[2] / "frontend" / "assets" / "poll_fence.js"
    program = r"""
const fs = require("node:fs");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const payload = {
  response: {
    "view-projection": {value: "perspective"},
    "display-options": {value: ["hydrogens"]},
    "agent-state-store": {data: {scene_id: "scene-a"}},
  },
  sideUpdate: {"view-projection": {value: "perspective"}},
};
const sandbox = {
  console, JSON, Math, Number, Object, String, Boolean, Array, Promise,
  document: {addEventListener() {}, readyState: "complete"},
  setTimeout() {},
  setInterval() { return 0; },
  clearInterval() {},
  Headers: function () { this.delete = function () {}; },
  Response: function (body) { this.body = body; },
  __mvProjectionTickets: 0,
  __mvChecklistTickets: 0,
};
sandbox.window = sandbox;
sandbox.fetch = function () {
  return Promise.resolve({
    status: 200,
    statusText: "OK",
    headers: {},
    clone() { return this; },
    json() { return Promise.resolve(JSON.parse(JSON.stringify(payload))); },
  });
};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), sandbox);
const fence = sandbox.MatterVisPollFence;
const started = fence.requestControlFence(JSON.stringify({
  changedPropIds: ["agent-state-store.data"],
}));
assert.equal(fence.staleControlOutputs(started).projection, false);
assert.equal(fence.staleControlOutputs(started).checklist, false);
const lateBody = JSON.stringify({changedPropIds: ["material-selector.value"]});
const late = sandbox.fetch("/_dash-update-component", {body: lateBody});
sandbox.__mvProjectionTickets = 1;
sandbox.__mvChecklistTickets = 1;
const omit = fence.staleControlOutputs(started);
assert.equal(omit.projection, true);
assert.equal(omit.checklist, true);
const stripped = fence.omitStaleControls(payload, omit);
assert.equal(stripped.response["view-projection"], undefined);
assert.equal(stripped.response["display-options"], undefined);
assert.equal(stripped.sideUpdate["view-projection"], undefined);
assert.equal(stripped.response["agent-state-store"].data.scene_id, "scene-a");
assert.equal(payload.response["view-projection"].value, "perspective");
const ticket = fence.requestControlFence(JSON.stringify({
  changedPropIds: ["view-projection-ticket.data"],
}));
assert.equal(fence.staleControlOutputs(ticket).projection, false);
const checklist = fence.requestControlFence(JSON.stringify({
  changedPropIds: ["display-options.value"],
}));
assert.equal(fence.staleControlOutputs(checklist).checklist, false);
sandbox.__mvProjectionHold = {value: "orthographic", ticket: 1};
const hydration = fence.requestControlFence(JSON.stringify({
  changedPropIds: ["agent-state-store.data"],
}));
assert.equal(fence.staleControlOutputs(hydration).projection, true);
assert.equal(fence.staleControlOutputs(hydration).checklist, false);
late.then(function (response) {
  const dropped = JSON.parse(response.body);
  assert.equal(dropped.response["view-projection"], undefined);
  assert.equal(dropped.response["display-options"], undefined);
  assert.equal(dropped.response["agent-state-store"].data.scene_id, "scene-a");
  process.exit(0);
}).catch(function (error) {
  console.error(error);
  process.exit(1);
});
setTimeout(function () {
  console.error("stale control outputs were not removed");
  process.exit(1);
}, 1000);
"""
    completed = subprocess.run(
        ["node", "-e", program, str(script)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr + completed.stdout


def test_projection_click_carries_scene_generation_and_client():
    """The radio click uses the same ticket fields the server orders."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed to execute the frontend regression")
    script = Path(__file__).resolve().parents[2] / "frontend" / "assets" / "poll_fence.js"
    program = r"""
const fs = require("node:fs");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const listeners = {};
const group = {
  querySelector(sel) {
    return sel === "input:checked" ? {value: "perspective"} : null;
  },
};
const input = {
  tagName: "INPUT",
  value: "orthographic",
  closest(sel) {
    if (sel === "#view-projection") return group;
    return null;
  },
};
const sandbox = {
  console, JSON, Math, Number, Object, String, Boolean, Array, Promise,
  document: {
    addEventListener(type, fn) { listeners[type] = fn; },
    querySelector(sel) {
      if (sel === "#crystal-graph .js-plotly-plot") {
        return {layout: {meta: {mattervis_render: {scene_generation: 7}}}};
      }
      return null;
    },
    readyState: "complete",
  },
  setTimeout() {},
  setInterval() { return 0; },
  clearInterval() {},
  __mvClientId: "browser-a",
  __mvProjectionTickets: 0,
};
sandbox.window = sandbox;
sandbox.fetch = function () { return Promise.resolve({}); };
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), sandbox);
listeners.pointerdown({isTrusted: true, target: input});
const click = sandbox.__mvProjectionClick;
assert.equal(click.value, "orthographic");
assert.equal(click.ticket, 1);
assert.equal(click.scene_generation, 7);
assert.equal(click.client_id, "browser-a");
"""
    completed = subprocess.run(
        ["node", "-e", program, str(script)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr + completed.stdout


def test_switch_only_echoes_changed_sidebar_values(tmp_path, monkeypatch):
    backend, sync = _sync(tmp_path, monkeypatch)
    try:
        current = backend.get_state()
        sidebar = _sidebar(current)
        target = backend.create_scene(structure=current["structure"], label="Other")["id"]
        backend.patch_state({"axis_scale": 0.2}, scene_id=target, broadcast=False)
        _trigger(monkeypatch, "scene-tabs.value")
        result = sync(None, None, None, target, None, None, *sidebar, 1, "switch-diff")
        assert result[3] is no_update
        assert result[10] == 0.2
        # Every option list and its selection stay paired: fragment index
        # (options filled by refresh_fragment_options), property field and
        # colormap. An unchanged selection could be cleared by new options.
        for index in (11, 13, 14, 17, 18):
            assert result[index] is not no_update, index
        assert result[-3]["scene_id"] == target
        assert result[-1]["scene_id"] == target
    finally:
        backend.close()


def test_always_sent_switch_selections_name_their_outputs(tmp_path):
    class _Recording(_CallbackRegistry):
        def callback(self, *args, **kwargs):
            def keep(fn):
                self.callbacks[fn.__name__] = (fn, args)
                return fn

            return keep

    backend = ViewerBackend(preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path))
    try:
        registry = _Recording()
        callbacks_state.register_state_callbacks(registry, backend)
        _, args = registry.callbacks["sync_agent_state"]
        outputs = [(o.component_id, o.component_property) for o in args if isinstance(o, Output)]
        assert [outputs[index] for index in _SWITCH_ALWAYS_SENT_SELECTIONS] == [
            ("topology-site-index", "value"),
            ("property-field-selector", "value"),
            ("property-colormap-input", "value"),
        ]
    finally:
        backend.close()
