"""Single-flight scene resync and graph-binding disposal (issue 411, WP3).

The programs run the real browser assets in Node ``vm`` sandboxes with fake
``fetch``, ``AbortController``, timers, observers and event targets. They
do not sleep: virtual time is advanced explicitly.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]

# Shared fakes: virtual timers for the resync owner, a controllable fetch, and
# a page sandbox that runs mattervis.js up to the right-click section.
_PRELUDE = r"""
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const root = process.argv[1];
const source = fs.readFileSync(root + '/frontend/assets/mattervis.js', 'utf8');
const resyncSource = fs.readFileSync(root + '/frontend/assets/scene_resync.js', 'utf8');
const flush = () => new Promise((resolve) => setImmediate(resolve));

let clock = 0, nextTimer = 1;
const timers = new Map();
const timerApi = {
  setTimeout(fn, ms) { const id = nextTimer++; timers.set(id, {fn, at: clock + Number(ms || 0)}); return id; },
  clearTimeout(id) { timers.delete(id); },
};
async function advance(ms) {
  const end = clock + ms;
  for (;;) {
    let best = null;
    for (const [id, timer] of timers) {
      if (timer.at <= end && (!best || timer.at < best[1].at)) best = [id, timer];
    }
    if (!best) break;
    timers.delete(best[0]);
    clock = best[1].at;
    best[1].fn();
    await flush();
  }
  clock = end;
}

function FakeAbortController() {
  const signal = {aborted: false};
  this.signal = signal;
  this.abort = () => { signal.aborted = true; };
}
const fetches = [];
const win = {
  Plotly: null, WebSocket: null, location: {protocol: 'http:', host: 'localhost'},
  dash_clientside: {set_props: () => true},
  AbortController: FakeAbortController,
  MatterVisViewUpdates: {submit: () => Promise.resolve('applied')},
  fetch(url, init) {
    let resolve, reject;
    const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
    const scene = decodeURIComponent(String(url).split('scene_id=')[1] || '');
    fetches.push({url: String(url), scene, init, resolve, reject, settled: false});
    return promise;
  },
};
function live(entry) { return !entry.settled && !(entry.init && entry.init.signal && entry.init.signal.aborted); }
function outstanding() { return fetches.filter(live); }
function respond(entry, body) {
  entry.settled = true;
  entry.resolve({ok: true, json: () => Promise.resolve(body)});
}
function figureBody(scene, seq) {
  return {updates: [{scene_id: scene, type: 'figure', figure_seq: seq || 1, figure: {data: [{type: 'scatter3d'}], layout: {}}}]};
}
const pendingBody = () => ({updates: [], pending: true});
const emptyBody = () => ({updates: []});

function loadOwner() {
  const context = {window: win, setTimeout: timerApi.setTimeout, clearTimeout: timerApi.clearTimeout,
    Date: {now: () => clock}, console};
  vm.createContext(context);
  vm.runInContext(resyncSource, context);
  return win.MatterVisSceneResync;
}
"""


def _run(program: str) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed to execute the frontend regression")
    result = subprocess.run(
        [node, "-e", _PRELUDE + program, str(ROOT)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_resync_storm_keeps_one_chain_and_rejects_stale_responses():
    """100 A/B/C switches through all three entry points, with pending renders."""
    _run(r"""
const owner = loadOwner();
let selected = {id: 'scene-tab-A'};
const tabs = {querySelector: () => selected, querySelectorAll: () => [], dataset: {}};
const delivered = [];
win.__mvHandleFigurePayload = (payload) => { delivered.push(String(payload.scene_id)); };
const page = {console, Date, JSON, Number, String, Object, Array, Promise,
  setTimeout: () => 0, clearTimeout: () => {}, requestAnimationFrame: () => 0,
  MutationObserver: function () { this.observe = () => {}; this.disconnect = () => {}; },
  window: win,
  document: {getElementById: (id) => id === 'scene-tabs' ? tabs : null, querySelectorAll: () => [],
    addEventListener: () => {}}};
vm.createContext(page);
const prefix = source.slice(0, source.indexOf('  // ── Right-click menu'));
vm.runInContext(prefix + 'window.testScene={noteSceneTabIntent,syncSceneTabSelection,selectedSceneId};})();', page);
const api = win.testScene;

(async () => {
  api.syncSceneTabSelection(false);
  const scenes = ['A', 'B', 'C'];
  for (let i = 0; i < 99; i += 1) {
    const scene = scenes[(i + Math.floor(i / 3)) % 3];
    const kind = i % 3;
    if (kind === 0) api.noteSceneTabIntent({closest: () => ({id: 'scene-tab-' + scene})});
    else if (kind === 1) { selected = {id: 'scene-tab-' + scene}; api.syncSceneTabSelection(false); }
    else win.MatterVisSelectScene(scene);
    await flush();
    const snap = owner.snapshot();
    assert.ok(snap.live <= 1, 'more than one live resync chain');
    assert.ok(outstanding().length <= 1, 'more than one live resync fetch at step ' + i);
    assert.ok(timers.size <= 2, 'resync timers grew to ' + timers.size + ' at step ' + i);
    // A slow render: the server answers "pending" and the chain waits on
    // its single retry timer until the next switch supersedes it.
    if (i % 5 === 0 && outstanding().length) { respond(outstanding()[0], pendingBody()); await flush(); }
    if (i % 7 === 0) await advance(250);
    assert.ok(outstanding().length <= 1);
    assert.ok(timers.size <= 2);
  }
  win.MatterVisSelectScene('A');
  await flush();
  const current = outstanding();
  assert.equal(current.length, 1, 'the final selection has no live resync fetch');
  assert.equal(current[0].scene, 'A');
  const superseded = fetches.filter((entry) => entry !== current[0] && !entry.settled);
  assert.ok(superseded.length > 0);
  for (const entry of superseded) assert.equal(entry.init.signal.aborted, true, 'superseded fetch was not aborted');
  assert.ok(owner.snapshot().stats.aborted >= superseded.length);
  // Abort can lose the race: the old responses still arrive with frames.
  for (const entry of superseded) respond(entry, figureBody(entry.scene, 5));
  await flush();
  await flush();
  assert.deepEqual(delivered, [], 'a superseded response was delivered');
  assert.equal(api.selectedSceneId(), 'A', 'a stale response changed the selected scene');
  assert.equal(owner.snapshot().live, 1);
  respond(current[0], figureBody('A', 9));
  await flush();
  await flush();
  assert.deepEqual(delivered, ['A']);
  assert.equal(owner.snapshot().live, 0, 'the chain did not stop at its frame');
  assert.equal(timers.size, 0, 'retry or deadline timer survived completion');
  const before = fetches.length;
  await advance(5000);
  assert.equal(fetches.length, before, 'a finished chain kept fetching');
})().catch((error) => { console.error(error); process.exitCode = 1; });
""")


def test_resync_retries_stop_at_frame_cap_deadline_and_close():
    _run(r"""
const owner = loadOwner();
const limits = owner.limits;
const verdict = (scene, body) => {
  const hasFigure = !!(body && (body.updates || []).some((row) => row.figure));
  if (body && body.terminal) return {status: 'stop'};
  return hasFigure ? {status: 'done'} : {status: 'retry', pending: !!(body && body.pending)};
};
async function answerUntilIdle(makeBody) {
  let answered = 0;
  for (let guard = 0; guard < 1000 && owner.snapshot().live; guard += 1) {
    const open = outstanding();
    if (open.length) { respond(open[0], makeBody(answered)); answered += 1; await flush(); await flush(); }
    else await advance(limits.retry_ms);
  }
  return answered;
}
(async () => {
  // The frame arrives on the third answer: retries stop there.
  owner.start('frame', verdict);
  let answers = await answerUntilIdle((n) => n < 2 ? emptyBody() : figureBody('frame'));
  assert.equal(answers, 3);
  assert.equal(owner.snapshot().stats.completed, 1);
  assert.equal(timers.size, 0);

  // Nothing pending: the attempt cap ends the chain.
  owner.start('missing', verdict);
  answers = await answerUntilIdle(() => emptyBody());
  assert.equal(answers, limits.max_attempts + 1);
  assert.equal(owner.snapshot().stats.exhausted, 1);
  assert.equal(timers.size, 0);

  // A pending render gets the longer cap, still finite.
  owner.start('slow', verdict);
  answers = await answerUntilIdle(() => pendingBody());
  assert.equal(answers, limits.max_pending_attempts + 1);
  assert.equal(owner.snapshot().stats.exhausted, 2);
  assert.equal(timers.size, 0);

  // A fetch that never answers is aborted at the deadline.
  owner.start('hung', verdict);
  const hung = outstanding()[0];
  await advance(limits.deadline_ms - 1);
  assert.equal(owner.snapshot().live, 1);
  await advance(1);
  assert.equal(owner.snapshot().live, 0, 'deadline did not end the chain');
  assert.equal(hung.init.signal.aborted, true, 'deadline did not abort the hung fetch');
  assert.equal(owner.snapshot().stats.expired, 1);
  assert.equal(timers.size, 0);

  // The scene closes while the chain waits on its retry timer: the timer
  // is cleared and nothing is refetched. Another scene's close is ignored.
  owner.start('waiting', verdict);
  respond(outstanding()[0], pendingBody());
  await flush(); await flush();
  assert.equal(owner.snapshot().retry_pending, true);
  assert.equal(owner.forget('other'), false);
  assert.equal(owner.forget('waiting'), true);
  assert.equal(timers.size, 0);
  const count = fetches.length;
  await advance(limits.deadline_ms);
  assert.equal(fetches.length, count);

  // Closing the scene stops an in-flight chain and aborts its fetch.
  owner.start('closing', verdict);
  const closing = outstanding()[0];
  assert.equal(owner.forget('closing'), true);
  assert.equal(closing.init.signal.aborted, true);
  respond(closing, figureBody('closing'));
  await flush(); await flush();
  assert.equal(owner.snapshot().live, 0);

  // The same scene joins its live chain instead of starting another.
  owner.start('same', verdict);
  owner.start('same', verdict);
  owner.start('same', verdict);
  assert.equal(outstanding().length, 1);
  assert.equal(owner.snapshot().stats.joined, 2);
  owner.cancel();
  assert.equal(timers.size, 0);
  assert.equal(win.__mvCensus.resyncLive, 0);
})().catch((error) => { console.error(error); process.exitCode = 1; });
""")


def test_closed_scene_records_are_evicted_but_uncataloged_frames_are_kept():
    _run(r"""
const owner = loadOwner();
const page = {console, Date, JSON, Number, String, Object, Array, Promise,
  setTimeout: () => 0, clearTimeout: () => {}, requestAnimationFrame: () => 0,
  MutationObserver: function () { this.observe = () => {}; this.disconnect = () => {}; },
  window: win,
  document: {getElementById: () => null, querySelectorAll: () => [], addEventListener: () => {}}};
vm.createContext(page);
const prefix = source.slice(0, source.indexOf('  // ── Right-click menu'));
vm.runInContext(prefix + 'window.testMaps={pendingFigureByScene,latestFigureSeqByScene,' +
  'expectedRenderRevisionByScene,expectedCameraRevisionByScene,expectedSceneGenerationByScene,' +
  'pendingFigureRetryTimers,rememberExpectedRender};})();', page);
const updates = fs.readFileSync(root + '/frontend/assets/view_updates.js', 'utf8');
vm.runInContext(updates.replace('})(window);',
  'root.testClocks = {latestVersions, latestCameraRevision, parkedCameraByScene};})(window);'), page);
win.__mvServerCameraByScene = {};
win.__mvFittedFrames = {};
const cameras = [win.__mvServerCameraByScene, win.__mvFittedFrames];
const maps = win.testMaps;
const names = ['pendingFigureByScene', 'latestFigureSeqByScene', 'expectedRenderRevisionByScene',
  'expectedCameraRevisionByScene', 'expectedSceneGenerationByScene'];
function populate(scene, seq) {
  for (const book of cameras) book[scene] = {camera_revision: 1};
  for (const clock of Object.values(win.testClocks)) {
    clock[scene + ':1'] = 1;
    clock[scene + ':2'] = 2;
  }
  maps.rememberExpectedRender({scene_id: scene, render_revision: 1, camera_revision: 1, scene_generation: '1'}, true);
  maps.latestFigureSeqByScene[scene] = seq;
  maps.pendingFigureByScene[scene] = {scene_id: scene, figure_seq: seq, figure: {data: [], layout: {}}};
}
const forgotten = [];
win.__mvCameraCommitQueue = {forget(id) { forgotten.push(String(id)); }};
(async () => {
  populate('base', 1);
  win.MatterVisReconcileSceneCatalog({scenes: [{id: 'base', label: 'base'}], scene_catalog_seq: 1});
  for (let i = 0; i < 50; i += 1) {
    const scene = 's' + i;
    populate(scene, i + 2);
    win.MatterVisReconcileSceneCatalog({scenes: [{id: 'base', label: 'base'}, {id: scene, label: scene}],
      scene_catalog_seq: 2 * i + 2});
    owner.start(scene, () => ({status: 'retry', pending: true}));
    // The scene closes while its resync is still live.
    win.MatterVisReconcileSceneCatalog({scenes: [{id: 'base', label: 'base'}], scene_catalog_seq: 2 * i + 3});
    assert.equal(owner.snapshot().live, 0, 'a closed scene kept its resync chain');
    for (const book of cameras) assert.deepEqual(Object.keys(book), ['base']);
    for (const clock of Object.values(win.testClocks)) {
      assert.deepEqual(Object.keys(clock), ['base:1', 'base:2']);
    }
    for (const name of names) {
      assert.ok(Object.keys(maps[name]).length <= 1, name + ' grew across open/close: ' + Object.keys(maps[name]));
    }
  }
  for (const name of names) assert.ok(maps[name].base !== undefined, name + ' lost the open scene');
  // A frame parked before any catalog lists its scene is an upload in
  // flight, not a closed scene.
  populate('fresh', 99);
  win.MatterVisReconcileSceneCatalog({scenes: [{id: 'base', label: 'base'}], scene_catalog_seq: 500});
  for (const book of cameras) assert.ok(book.fresh);
  for (const clock of Object.values(win.testClocks)) assert.equal(clock['fresh:1'], 1);
  assert.ok(maps.pendingFigureByScene.fresh, 'an uncataloged parked frame was dropped');
  assert.equal(forgotten.includes('base'), false, 'the open scene lost its camera spacing');
  assert.equal(forgotten.includes('fresh'), false, 'an uncataloged scene was treated as closed');
  assert.equal(forgotten.filter((id) => id === 's49').length, 1, 'a closed scene did not drop camera spacing');
  assert.equal(fetches.filter(live).length, 0, 'closed-scene fetches stayed live');
})().catch((error) => { console.error(error); process.exitCode = 1; });
""")


def test_graph_replacement_disposes_compass_binding_and_listeners():
    """50 graph replacements keep one binding; old graphs stop processing events."""
    _run(r"""
const compassSource = source.slice(source.indexOf('/* Live compass overlay'));
function eventTarget() {
  const map = new Map();
  return {
    map,
    addEventListener(type, fn) { if (!map.has(type)) map.set(type, new Set()); map.get(type).add(fn); },
    removeEventListener(type, fn) { if (map.has(type)) map.get(type).delete(fn); },
    count() { let n = 0; for (const set of map.values()) n += set.size; return n; },
    handlers(type) { return [...(map.get(type) || [])]; },
    fire(type, event) { for (const fn of this.handlers(type)) fn(event || {}); },
  };
}
function makeGraph() {
  const gd = eventTarget();
  gd.plotly = new Map();
  gd.on = (name, fn) => { if (!gd.plotly.has(name)) gd.plotly.set(name, new Set()); gd.plotly.get(name).add(fn); };
  gd.removeListener = (name, fn) => { if (gd.plotly.has(name)) gd.plotly.get(name).delete(fn); };
  gd.plotlyCount = () => { let n = 0; for (const set of gd.plotly.values()) n += set.size; return n; };
  gd.isConnected = true;
  gd.layout = null;
  gd._fullLayout = {};
  return gd;
}
const pageTimers = new Map();
let pageTimerId = 1;
const pageSetTimeout = (fn, ms) => { const id = pageTimerId++; pageTimers.set(id, {fn, ms: Number(ms || 0)}); return id; };
const pageClearTimeout = (id) => { pageTimers.delete(id); };
const frames = [];
const cancelledFrames = [];
const pageWindow = eventTarget();
Object.assign(pageWindow, {
  requestAnimationFrame: (fn) => { frames.push(fn); return frames.length; },
  cancelAnimationFrame: (id) => { cancelledFrames.push(id); },
  setTimeout: pageSetTimeout, clearTimeout: pageClearTimeout,
});
const observers = [];
function FakeObserver(callback) {
  this.callback = callback; this.dead = false;
  this.observe = (node) => { this.node = node; };
  this.disconnect = () => { this.dead = true; };
  observers.push(this);
}
let current = makeGraph();
function wrapper() { return {querySelector: (selector) => selector === '.js-plotly-plot' ? current : null}; }
let graphRoot = wrapper();
const page = {console, Date, JSON, Math, Number, String, Object, Array, Promise, isFinite,
  setTimeout: pageSetTimeout, clearTimeout: pageClearTimeout, MutationObserver: FakeObserver,
  window: pageWindow,
  document: {readyState: 'complete', body: {}, querySelector: () => null, addEventListener: () => {},
    getElementById: (id) => id === 'crystal-graph' ? graphRoot : null}};
vm.createContext(page);
vm.runInContext(compassSource, page);
const census = () => pageWindow.__mvCensus;
const diag = pageWindow.__mv_compass_diag;
const perBinding = pageWindow.count();
const liveObserver = () => observers.filter((observer) => !observer.dead);
assert.equal(perBinding, 7, 'window listeners for one binding');
assert.equal(census().compassBindingsLive, 1);
assert.equal(pageWindow.MatterVisCompass.bound(), current);

// The live binding processes a drag.
current.fire('mousedown', {button: 0, clientX: 0, clientY: 0});
pageWindow.fire('mousemove', {clientX: 20, clientY: 0});
assert.equal(diag.drag_poll_starts, 1, 'the mounted graph did not process its drag');
pageWindow.fire('mouseup', {});

for (let cycle = 0; cycle < 50; cycle += 1) {
  const old = current;
  const oldDown = old.handlers('mousedown')[0];
  const oldMove = pageWindow.handlers('mousemove')[0];
  // Arm a drag on the old graph, then replace it mid-gesture.
  old.fire('mousedown', {button: 0, clientX: 0, clientY: 0});
  old.isConnected = false;
  current = makeGraph();
  liveObserver()[0].callback([]);
  assert.equal(pageWindow.count(), perBinding, 'window listeners grew at cycle ' + cycle);
  assert.equal(old.count(), 0, 'old graph kept DOM listeners');
  assert.equal(old.plotlyCount(), 0, 'old graph kept Plotly handlers');
  assert.equal(census().compassBindingsLive, 1);
  assert.equal(pageWindow.MatterVisCompass.bound(), current);
  const starts = diag.drag_poll_starts;
  oldDown({button: 0, clientX: 0, clientY: 0});
  oldMove({clientX: 40, clientY: 0});
  pageWindow.fire('mousemove', {clientX: 60, clientY: 0});
  assert.equal(diag.drag_poll_starts, starts, 'a replaced graph still processed pointer events');
}
assert.equal(census().compassBinds, 51);
assert.equal(census().compassDisposals, 50);
const firstPaint = [...pageTimers.values()].filter((timer) => timer.ms === 0);
assert.ok(firstPaint.length <= 1, 'first-paint timers of replaced graphs were not cleared');

// A replaced #crystal-graph wrapper gets a new observer; the old one stops.
const oldObserver = liveObserver()[0];
const previous = current;
previous.isConnected = false;
current = makeGraph();
graphRoot = wrapper();
pageWindow.MatterVisCompass.sync();
assert.equal(oldObserver.dead, true, 'the detached wrapper kept its observer');
assert.equal(liveObserver().length, 1);
assert.equal(pageWindow.MatterVisCompass.bound(), current);
assert.equal(previous.count() + previous.plotlyCount(), 0);
assert.equal(pageWindow.count(), perBinding);

// Unmount: the graph leaves and nothing replaces it.
current.isConnected = false;
const unmounted = current;
current = null;
liveObserver()[0].callback([]);
assert.equal(census().compassBindingsLive, 0);
assert.equal(pageWindow.count(), 0, 'window listeners survived unmount');
assert.equal(unmounted.count() + unmounted.plotlyCount(), 0);
assert.equal(pageWindow.MatterVisCompass.bound(), null);
""")
