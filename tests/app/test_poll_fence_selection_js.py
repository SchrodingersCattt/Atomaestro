"""The poll fence follows the selected tab, wherever the selection came from.

The server writes ``scene-tabs.value`` when it closes the active tab or
focuses a scene for an agent or an extension. Those selections never touch
a tab with the pointer. The fence must still treat polls for that scene as
current, and a projection click must name the scene its generation belongs
to.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
POLL_FENCE = ROOT / "frontend" / "assets" / "poll_fence.js"
VIEW_TRANSPORT = ROOT / "frontend" / "assets" / "view_transport.js"
CAMERA_CLIENTSIDE = ROOT / "mat_viewer" / "app" / "camera_clientside.py"


def _node():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed to execute the frontend regression")
    return node


def _run(program, *paths):
    completed = subprocess.run(
        [_node(), "-e", program, *(str(path) for path in paths)],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stderr + completed.stdout


def test_server_selected_tab_keeps_its_polls():
    program = r"""
const fs = require("node:fs");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const answers = [];
const sandbox = {
  console, JSON, Math, Number, Object, String, Boolean, Array, Promise,
  document: {addEventListener() {}, readyState: "complete"},
  setTimeout() {},
  setInterval() { return 0; },
  clearInterval() {},
  Headers: function () { this.delete = function () {}; },
  Response: function (body) { this.body = body; },
  __mvUiEpoch: 4,
  __mvUnackedEpoch: 0,
  __mvUserWrites: 0,
  __mvSelectedSceneId: "scene-a",
};
sandbox.window = sandbox;
sandbox.fetch = function () {
  const payload = answers.shift();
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
function read(response) {
  if (typeof response.body === "string") return Promise.resolve(JSON.parse(response.body));
  return response.json();
}
function poll(scene) {
  return JSON.stringify({
    output: [
      {id: "scene-tab-rename-input", property: "value"},
      {id: "agent-state-store", property: "data"},
    ],
    inputs: [
      {id: "agent-state-poll", property: "n_intervals", value: 7},
      {id: "scene-tabs", property: "value", value: scene},
    ],
    changedPropIds: ["agent-state-poll.n_intervals"],
  });
}
// Closing the active tab: the tab DOM callback writes the new value.
const tabWriter = JSON.stringify({
  output: "..scene-tabs.children...scene-tab-close-row.children...scene-tabs.value..",
  outputs: [
    {id: "scene-tabs", property: "children"},
    {id: "scene-tab-close-row", property: "children"},
    {id: "scene-tabs", property: "value"},
  ],
  inputs: [{id: "scene-event-store", property: "data", value: {action: "close"}}],
  changedPropIds: ["scene-event-store.data"],
  state: [{id: "scene-tabs", property: "value", value: "scene-a"}],
});
answers.push({multi: true, response: {"scene-tabs": {value: "scene-b", children: []}}});
sandbox.fetch("/_dash-update-component", {body: tabWriter}).then(read).then(function (applied) {
  assert.equal(applied.response["scene-tabs"].value, "scene-b");
  assert.equal(sandbox.__mvSelectedSceneId, "scene-b", "a server-written tab did not move the fence");
  assert.equal(sandbox.__mvUiEpoch, 4, "a server selection must not open an epoch");
  answers.push({multi: true, response: {"agent-state-store": {data: {scene_id: "scene-b", axis_scale: 2}}}});
  return sandbox.fetch("/_dash-update-component", {body: poll("scene-b")});
}).then(read).then(function (kept) {
  assert.equal(kept.response["agent-state-store"].data.axis_scale, 2, "the poll for the shown tab was dropped");
  // A scene-tab sync names the tab it was fired for, even when no
  // tab-writer response was seen first.
  const sync = JSON.stringify({
    output: [
      {id: "material-selector", property: "value"},
      {id: "agent-state-store", property: "data"},
    ],
    inputs: [
      {id: "agent-state-poll", property: "n_intervals", value: 7},
      {id: "scene-tabs", property: "value", value: "scene-c"},
    ],
    changedPropIds: ["scene-tabs.value"],
  });
  answers.push({multi: true, response: {"agent-state-store": {data: {scene_id: "scene-c"}}}});
  const pending = sandbox.fetch("/_dash-update-component", {body: sync});
  assert.equal(sandbox.__mvSelectedSceneId, "scene-c");
  assert.equal(sandbox.__mvUiEpoch, 4);
  return pending;
}).then(read).then(function (synced) {
  assert.equal(synced.response["agent-state-store"].data.scene_id, "scene-c");
  answers.push({multi: true, response: {"agent-state-store": {data: {scene_id: "scene-c", axis_scale: 3}}}});
  return sandbox.fetch("/_dash-update-component", {body: poll("scene-c")});
}).then(read).then(function (kept) {
  assert.equal(kept.response["agent-state-store"].data.axis_scale, 3);
  // A poll that left for the previous tab is still dropped.
  answers.push({multi: true, response: {"agent-state-store": {data: {scene_id: "scene-b", axis_scale: 9}}}});
  return sandbox.fetch("/_dash-update-component", {body: poll("scene-b")});
}).then(read).then(function (dropped) {
  assert.equal(JSON.stringify(dropped.response), "{}");
  process.exit(0);
}).catch(function (error) {
  console.error(error);
  process.exit(1);
});
setTimeout(function () {
  console.error("poll fence did not settle");
  process.exit(1);
}, 2000);
"""
    _run(program, POLL_FENCE)


def test_projection_click_names_the_canvas_scene():
    program = r"""
const fs = require("node:fs");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const listeners = [];
const plot = {layout: {meta: {mattervis_render: {scene_id: "scene-a", scene_generation: 3}}}};
const document = {
  addEventListener(name, fn, capture) { listeners.push({name, fn, capture}); },
  readyState: "complete",
  querySelector(selector) { return selector === "#crystal-graph .js-plotly-plot" ? plot : null; },
};
const sandbox = {
  console, JSON, Math, Number, Object, String, Boolean, Array, Promise, document,
  setTimeout() {}, setInterval() { return 0; }, clearInterval() {},
};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), sandbox);
const pointer = listeners.find((item) => item.name === "pointerdown" && item.capture);
assert.ok(pointer);
const radio = {
  tagName: "INPUT",
  value: "orthographic",
  closest(selector) { return selector === "#view-projection" ? {} : null; },
};
sandbox.__mvClientId = "mv-page";
pointer.fn({isTrusted: true, target: radio});
const click = sandbox.__mvProjectionClick;
assert.equal(click.scene_id, "scene-a", "the click did not name the scene its generation belongs to");
assert.equal(click.scene_generation, 3);
// The Dash clientside callback forwards that scene with the ticket.
const text = fs.readFileSync(process.argv[2], "utf8");
const start = text.indexOf("function(value)");
const end = text.indexOf('Output("view-projection-ticket"');
assert.ok(start > 0 && end > start);
const body = text.slice(start, end);
const source = body.slice(0, body.lastIndexOf("}") + 1);
sandbox.dash_clientside = {no_update: "NO"};
const mint = vm.runInContext("(" + source + ")", sandbox);
const ticket = mint("orthographic");
assert.equal(ticket.scene_id, "scene-a");
assert.equal(ticket.scene_generation, 3);
assert.equal(ticket.client_id, "mv-page");
assert.equal(ticket.ticket, 1);
"""
    _run(program, POLL_FENCE, CAMERA_CLIENTSIDE)


def test_figure_subscription_names_the_page_scene():
    program = r"""
const fs = require("node:fs");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const sent = [];
class Socket {
  constructor(url) { this.url = url; this.listeners = {}; Socket.last = this; }
  addEventListener(name, fn) { this.listeners[name] = fn; }
  send(value) { sent.push(JSON.parse(value)); }
}
const window = {
  WebSocket: Socket,
  Plotly: {},
  location: {protocol: "http:", host: "localhost:8058"},
  __mvSelectedSceneId: "scene-b",
  __mvClientId: "mv-page",
  requestAnimationFrame() {},
};
const sandbox = {window, JSON, Number, String, setTimeout() {}, clearTimeout() {}};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), sandbox);
window.MatterVisViewTransport.connect();
Socket.last.listeners.open();
assert.equal(sent[0].type, "subscribe_figure");
assert.equal(sent[0].scene_id, "scene-b");
assert.equal(sent[0].client_id, "mv-page");
"""
    _run(program, VIEW_TRANSPORT)


def test_projection_press_only_holds_hydration_for_a_real_change():
    program = r"""
const fs = require("node:fs");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const handlers = {};
const document = {
  addEventListener(type, fn) { handlers[type] = fn; },
  querySelector() { return null; },
};
const sandbox = {
  document,
  setTimeout() {},
  setInterval() {},
  fetch() { return Promise.resolve({}); },
};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), sandbox);
const group = {querySelector() { return {value: "perspective"}; }};
const radio = {
  tagName: "INPUT", value: "orthographic",
  closest(selector) { return selector === "#view-projection" ? group : null; },
};
function press(props = {}) {
  handlers.pointerdown({target: radio, button: 0, pointerId: 1, ...props});
}
function held() {
  const fence = sandbox.MatterVisPollFence;
  return fence.staleControlOutputs(fence.requestControlFence("{}")).projection;
}

press({button: 2});
assert.ok(!sandbox.__mvProjectionClick);
press({target: {...radio, value: "perspective"}});
assert.ok(!sandbox.__mvProjectionClick);
press({target: {...radio, disabled: true}});
assert.equal(held(), false);
assert.ok(!sandbox.__mvProjectionClick);
press();
assert.equal(held(), true);
handlers.pointercancel({type: "pointercancel", pointerId: 2});
assert.equal(held(), true);
handlers.pointercancel({type: "pointercancel", pointerId: 1});
assert.equal(held(), false);
assert.ok(!sandbox.__mvProjectionClick);

press();
handlers.pointerup({type: "pointerup", pointerId: 1, target: {}});
radio.checked = true;
handlers.click({target: radio, detail: 0});
assert.equal(held(), false, "a release outside the input has no ticket response");
assert.ok(!sandbox.__mvProjectionClick);

radio.checked = false;
press();
handlers.pointerup({type: "pointerup", pointerId: 1, target: radio});
radio.checked = true;
handlers.keydown({target: radio, key: " "});
handlers.click({target: radio, detail: 0});
assert.equal(held(), false, "keyboard activation cannot revive an abandoned press");

radio.checked = false;
press();
radio.checked = true;
handlers.pointerup({type: "pointerup", pointerId: 1, target: radio});
handlers.click({target: radio});
assert.equal(held(), false, "hydration checked this radio before release");

radio.checked = false;
press();
const label = {closest() { return this; }, querySelector() { return radio; }};
handlers.pointerup({type: "pointerup", pointerId: 1, target: label});
radio.checked = true;
handlers.click({target: radio, detail: 0});
assert.equal(held(), true, "a delayed label click must still reserve the radio");
assert.equal(sandbox.__mvProjectionClick.value, "orthographic");
sandbox.__mvProjectionClick = null;  // Dash consumed this ticket.
assert.equal(held(), true, "keep the hold until the ticket request settles");
sandbox.fetch("/_dash-update-component", {
  body: JSON.stringify({changedPropIds: ["view-projection-ticket.data"]}),
}).then(() => assert.equal(held(), false, "ticket response must release the radio"));
"""
    _run(program, POLL_FENCE)
