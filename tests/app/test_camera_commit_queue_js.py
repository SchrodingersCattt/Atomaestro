"""Camera persistence sends one final pose per gesture (issue #411, WP2).

``frontend/assets/camera_commit.js`` sits between the relayout classifier
in ``camera_clientside.py`` and the ``capture_camera`` server callback.
These tests drive it with a fake clock so the commit counts are exact.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
COMMIT_JS = ROOT / "frontend" / "assets" / "camera_commit.js"
CAMERA_CLIENTSIDE = ROOT / "mat_viewer" / "app" / "camera_clientside.py"
CALLBACKS_VIEW = ROOT / "mat_viewer" / "app" / "callbacks_view.py"

HARNESS = r"""
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const source = fs.readFileSync(process.argv[1], 'utf8');
let clock = 1000;
const timers = new Map();
let nextTimer = 1;
function fakeSetTimeout(fn, ms) { const id = nextTimer++; timers.set(id, {fn, at: clock + Number(ms || 0)}); return id; }
function fakeClearTimeout(id) { timers.delete(id); }
function advance(ms) {
  const end = clock + ms;
  for (;;) {
    let best = null;
    for (const [id, timer] of timers) {
      if (timer.at <= end && (!best || timer.at < best[1].at)) best = [id, timer];
    }
    if (!best) break;
    timers.delete(best[0]);
    clock = Math.max(clock, best[1].at);
    best[1].fn();
  }
  clock = end;
}
const sandbox = {console, Promise, JSON, Math, Number, Object, String, Array, Date,
  setTimeout: fakeSetTimeout, clearTimeout: fakeClearTimeout};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(source, sandbox);
const api = sandbox.MatterVisCameraCommit;
assert.ok(api && typeof api.create === 'function', 'camera_commit.js did not publish its factory');
const C = api.constants;
let sent = [];
function makeQueue() {
  sent = [];
  return api.create({now: () => clock, setTimeout: fakeSetTimeout, clearTimeout: fakeClearTimeout,
    send(capture) { sent.push(capture); return true; }});
}
function pose(scene, x, extra) {
  return Object.assign({scene_id: scene, scene_generation: 5, camera_revision: 1, seq: clock,
    relayout: {'scene.camera': {eye: {x: x, y: 1, z: 1}, center: {x: 0, y: 0, z: 0}, up: {x: 0, y: 0, z: 1},
      projection: {type: 'perspective'}}}}, extra || {});
}
function dotted(scene, x, extra) {
  return Object.assign({scene_id: scene, scene_generation: 5, camera_revision: 1, seq: clock,
    relayout: {'scene.camera.eye': {x: x, y: 1.7, z: 0.3}, 'scene.camera.center': {x: 0, y: 0, z: 0},
      'scene.camera.up': {x: 0, y: 0, z: 1}, 'scene.camera.projection.type': 'orthographic'}}, extra || {});
}
function eyeX(capture) {
  const r = capture.relayout;
  return (r['scene.camera'] ? r['scene.camera'].eye : r['scene.camera.eye']).x;
}
function ack(queue) {
  const token = queue.noteRequestStarted();
  assert.ok(token, 'no capture was in flight');
  queue.noteRequestSettled(token);
}
"""


def _run_node(body: str, *paths: Path) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed to execute the frontend regression")
    program = HARNESS + textwrap.dedent(body)
    result = subprocess.run(
        [node, "-e", program, *(str(path) for path in (COMMIT_JS, *paths))],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_one_pointer_gesture_sends_one_final_commit():
    _run_node(
        r"""
        let queue = makeQueue();
        // Samples while the button is down are held, however many arrive.
        for (let i = 0; i < 60; i++) {
          assert.equal(queue.offer(dotted('a', 1 + i / 100), 'live'), null, 'a live sample was sent');
          advance(16);
        }
        assert.equal(sent.length, 0);
        queue.noteGestureEnd('pointer');
        // Plotly's mouseup commit replaces the held samples and is sent at once.
        const commit = queue.offer(pose('a', 2.5), 'now');
        assert.ok(commit, 'the gesture commit was not sent');
        assert.equal(eyeX(commit), 2.5);
        advance(C.POINTER_SETTLE_MS + C.WHEEL_SETTLE_MS + 1000);
        assert.equal(sent.length, 0, 'the superseded live samples were sent as well');
        assert.equal(queue.snapshot().stats.sent, 1, 'one gesture produced more than one commit');

        // Without a mouseup commit the last held sample is the final pose.
        queue = makeQueue();
        for (let i = 0; i < 40; i++) { queue.offer(dotted('a', 1 + i / 10), 'live'); advance(16); }
        queue.noteGestureEnd('pointer');
        assert.equal(sent.length, 0, 'the pose was sent before the pointer settled');
        advance(C.POINTER_SETTLE_MS);
        assert.equal(sent.length, 1, 'pointer-up did not flush the held pose');
        assert.ok(Math.abs(eyeX(sent[0]) - 4.9) < 1e-9, 'the flushed pose is not the latest sample');
        assert.equal(sent[0].relayout['scene.camera.projection.type'], 'orthographic');
        assert.equal(sent[0].scene_id, 'a');
        assert.equal(sent[0].camera_revision, 1);

        // pointercancel discards the held samples: the canvas paints the
        // accepted camera after a cancel.
        queue = makeQueue();
        queue.offer(dotted('a', 3), 'live');
        queue.noteGestureEnd('cancel');
        advance(5000);
        assert.equal(sent.length, 0, 'a cancelled gesture was stored');
        assert.equal(queue.snapshot().pending.length, 0);
        """
    )


def test_wheel_burst_sends_one_trailing_commit():
    _run_node(
        r"""
        const queue = makeQueue();
        for (let i = 0; i < 100; i++) {
          assert.equal(queue.offer(dotted('a', 1 + i / 100), 'wheel'), null, 'a wheel step was sent');
          advance(20);
        }
        assert.equal(sent.length, 0, 'the burst sent before it settled');
        advance(C.WHEEL_SETTLE_MS);
        assert.equal(sent.length, 1, 'the burst did not produce exactly one trailing commit');
        assert.ok(Math.abs(eyeX(sent[0]) - 1.99) < 1e-9, 'the trailing commit is not the final wheel pose');
        assert.equal(sent[0].relayout['scene.camera.projection.type'], 'orthographic');
        ack(queue);
        advance(5000);
        assert.equal(sent.length, 1);
        assert.equal(queue.snapshot().stats.superseded, 99);
        """
    )


def test_latest_pose_wins_while_a_commit_is_in_flight():
    _run_node(
        r"""
        const queue = makeQueue();
        const first = queue.offer(pose('a', 1), 'now');
        assert.ok(first, 'an idle queue held a settled pose');
        for (let i = 2; i <= 8; i++) {
          assert.equal(queue.offer(pose('a', i), 'now'), null, 'a second request started while one was in flight');
        }
        const snap = queue.snapshot();
        assert.equal(snap.inflight, 'a');
        assert.equal(snap.pending.length, 1, 'more than one pending pose was kept');
        advance(C.REQUEST_START_TIMEOUT_MS - 1);
        const token = queue.noteRequestStarted();
        advance(C.REQUEST_SETTLE_TIMEOUT_MS - 1);
        assert.equal(sent.length, 0, 'the pending pose went out before the in-flight request settled');
        queue.noteRequestSettled(token);
        assert.equal(sent.length, 1);
        assert.equal(eyeX(sent[0]), 8, 'the latest pose did not win');
        ack(queue);
        assert.equal(queue.snapshot().inflight, null);

        // Two dotted commits for one scene keep the server gate's spacing.
        advance(C.MIN_SPACING_MS);
        assert.ok(queue.offer(dotted('a', 9), 'now'), 'a spaced dotted commit was held');
        ack(queue);
        assert.equal(queue.offer(dotted('a', 10), 'now'), null, 'a dotted commit ignored the spacing');
        advance(C.MIN_SPACING_MS);
        assert.equal(eyeX(sent.at(-1)), 10, 'the spaced dotted commit was lost');

        // A request that never starts frees the slot.
        const stuck = makeQueue();
        assert.ok(stuck.offer(pose('a', 1), 'now'));
        assert.equal(stuck.offer(pose('a', 2), 'now'), null);
        advance(C.REQUEST_START_TIMEOUT_MS);
        assert.equal(sent.length, 1, 'a request that never started held the slot');
        assert.equal(eyeX(sent[0]), 2);
        """
    )


def test_commit_seq_increases_and_a_closed_scene_drops_spacing():
    _run_node(
        r"""
        const queue = makeQueue();
        const first = queue.offer(pose('a', 1), 'now');
        assert.equal(first.commit_seq, 1);
        assert.equal(typeof first.commit_page, 'string');
        assert.ok(first.commit_page.length > 0);
        ack(queue);
        assert.equal(queue.offer(dotted('a', 2), 'now'), null, 'spacing did not hold the next dotted commit');
        queue.forget('a');
        const resumed = queue.offer(dotted('a', 3), 'now');
        assert.ok(resumed, 'forget left the spacing record in place');
        assert.equal(resumed.commit_seq, 2);
        assert.equal(resumed.commit_page, first.commit_page);
        assert.equal(eyeX(resumed), 3);

        // A wheel pose for a scene that then closes is not sent.
        queue.offer(dotted('gone', 4), 'wheel');
        queue.forget('gone');
        advance(C.WHEEL_SETTLE_MS + 1000);
        assert.equal(sent.filter((item) => item.scene_id === 'gone').length, 0, 'a closed scene was committed');

        // The late acknowledgement of a request that was in flight at close
        // does not put the spacing record back.
        const late = makeQueue();
        const held = late.offer(dotted('b', 1), 'now');
        assert.equal(held.commit_seq, 1);
        const token = late.noteRequestStarted();
        late.forget('b');
        late.noteRequestSettled(token);
        const after = late.offer(dotted('b', 2), 'now');
        assert.ok(after, 'the late ack restored spacing for a closed scene');
        assert.equal(after.commit_seq, 2);
        """
    )


def test_fit_reset_and_projection_are_not_overwritten_by_a_pending_pose():
    _run_node(
        r"""
        const queue = makeQueue();
        // A wheel pose is held; Fit/Reset/projection advance the revision.
        queue.offer(dotted('a', 3), 'wheel');
        queue.noteServerCamera('a', {camera_revision: 2, scene_generation: 5});
        advance(C.WHEEL_SETTLE_MS * 4);
        assert.equal(sent.length, 0, 'a pose from before Fit/Reset was sent');
        assert.equal(queue.snapshot().stats.discarded, 1);

        // The accepted answer to our own drag keeps the revision: no discard.
        queue.offer(pose('a', 4, {camera_revision: 2}), 'wheel');
        queue.noteServerCamera('a', {camera_revision: 2, scene_generation: 5});
        advance(C.WHEEL_SETTLE_MS);
        assert.equal(sent.length, 1, 'the same-revision acknowledgement dropped the user pose');
        ack(queue);

        // A pose pending behind an in-flight commit loses to a projection
        // command for that scene.
        assert.ok(queue.offer(pose('a', 5, {camera_revision: 2}), 'now'));
        assert.equal(queue.offer(pose('a', 6, {camera_revision: 2}), 'now'), null);
        queue.noteServerCamera('a', {camera_revision: 3, scene_generation: 5});
        ack(queue);
        advance(5000);
        assert.equal(sent.length, 1, 'a stale pending pose followed the projection command');

        // A scene reload (new generation) also drops it.
        queue.offer(pose('a', 7, {camera_revision: 3}), 'wheel');
        queue.noteServerCamera('a', {camera_revision: 3, scene_generation: 6});
        advance(5000);
        assert.equal(sent.length, 1, 'a pose from the previous scene generation was sent');
        // Another scene's camera does not touch this scene's pose.
        queue.offer(pose('a', 8, {camera_revision: 3}), 'wheel');
        queue.noteServerCamera('b', {camera_revision: 99, scene_generation: 1});
        advance(C.WHEEL_SETTLE_MS);
        assert.equal(sent.length, 2);
        assert.equal(eyeX(sent[1]), 8);
        """
    )


def test_rapid_tab_handoff_flushes_each_pose_to_its_own_scene():
    _run_node(
        r"""
        const queue = makeQueue();
        queue.offer(dotted('a', 3), 'wheel');
        // Clicking tab B is a pointerdown: the A pose is flushed to A now.
        queue.flush();
        assert.equal(sent.length, 1, 'the tab click did not flush the pending pose');
        assert.equal(sent[0].scene_id, 'a');
        // The user zooms B while A is still in flight, then returns to A.
        queue.offer(dotted('b', 4, {camera_revision: 7, scene_generation: 2}), 'wheel');
        queue.offer(dotted('a', 5), 'wheel');
        queue.flush();
        assert.equal(sent.length, 1, 'a second request started while A was in flight');
        ack(queue);
        assert.equal(sent.length, 2);
        assert.equal(sent[1].scene_id, 'b', 'the older pending scene did not go first');
        assert.equal(eyeX(sent[1]), 4);
        assert.equal(sent[1].camera_revision, 7);
        ack(queue);
        advance(C.MIN_SPACING_MS);
        assert.equal(sent.length, 3);
        assert.equal(sent[2].scene_id, 'a');
        assert.equal(eyeX(sent[2]), 5);
        assert.equal(sent[2].camera_revision, 1, 'the A pose took the B fence');
        // A pose with another fence replaces the pending pose instead of
        // merging into it.
        ack(queue);
        queue.offer(dotted('a', 6), 'wheel');
        queue.offer(pose('a', 7, {camera_revision: 4}), 'wheel');
        advance(C.WHEEL_SETTLE_MS + C.MIN_SPACING_MS);
        assert.equal(sent.at(-1).camera_revision, 4);
        assert.equal(eyeX(sent.at(-1)), 7);
        """
    )


def test_dotted_and_whole_relayouts_merge_into_one_complete_pose():
    _run_node(
        r"""
        const merge = api.mergeRelayout;
        const whole = {'scene.camera': {eye: {x: 1, y: 2, z: 3}, center: {x: 0, y: 0, z: 0}, up: {x: 0, y: 0, z: 1}, projection: {type: 'perspective'}}};
        const later = merge(whole, {'scene.camera.eye.x': 4});
        assert.deepEqual(JSON.parse(JSON.stringify(later['scene.camera'].eye)), {x: 4, y: 2, z: 3});
        assert.equal(later['scene.camera'].projection.type, 'perspective');
        const replaced = merge({'scene.camera.eye': {x: 1, y: 1, z: 1}}, whole);
        assert.equal(replaced, whole, 'a newer whole camera did not replace the older dotted pose');
        const both = merge({'scene.camera.eye': {x: 1, y: 1, z: 1}, 'scene.camera.projection.type': 'orthographic'},
          {'scene.camera.center': {x: 0.5}});
        assert.equal(both['scene.camera.eye'].x, 1);
        assert.equal(both['scene.camera.center'].x, 0.5);
        assert.equal(both['scene.camera.projection.type'], 'orthographic');
        assert.equal(api.changesCapture(JSON.stringify({changedPropIds: ['camera-capture-store.data']})), true);
        assert.equal(api.changesCapture(JSON.stringify({changedPropIds: ['agent-state-poll.n_intervals'], inputs: ['camera-capture-store.data']})), false);
        """
    )


def test_classifier_hands_wheel_poses_to_the_queue():
    callbacks = CAMERA_CLIENTSIDE.read_text(encoding="utf-8")
    start = callbacks.index('            """\n            function(relayout) {')
    start = callbacks.index("function(relayout)", start)
    end = callbacks.index('            """', start)
    capture_callback = textwrap.dedent(callbacks[start:end]).strip()
    _run_node(
        "const callbackSource = " + json.dumps(capture_callback) + ";\n" + r"""
        const queue = makeQueue();
        let mounted = {scene_id: 'ionic', scene_generation: 5, camera_revision: 1};
        const document = {querySelector: () => ({layout: {meta: {mattervis_render: mounted}}})};
        const window = {dash_clientside: {no_update: 'NO'}, __mvCameraCommitQueue: queue,
          __mvGestureSceneId: 'ionic', __mvLastGestureSceneId: 'ionic', __mvGestureKind: 'wheel',
          __mvGestureEndedAt: 0, __mvGestureSceneGeneration: 5, __mvGestureCameraRevision: 1};
        const box = {window, document, Date, Number, String, Object, Math};
        vm.createContext(box);
        const capture = vm.runInContext('(' + callbackSource + ')', box);
        for (let i = 0; i < 30; i++) {
          const result = capture({'scene.camera.eye': {x: 1 + i / 10, y: 1, z: 1}, 'scene.camera.center': {x: 0, y: 0, z: 0}, 'scene.camera.up': {x: 0, y: 0, z: 1}});
          assert.equal(result, 'NO', 'a wheel step wrote camera-capture-store');
          advance(16);
        }
        assert.equal(window.__mvCaptureDiag.reason, 'wheel');
        advance(C.WHEEL_SETTLE_MS);
        assert.equal(sent.length, 1, 'the wheel burst did not send one commit');
        assert.equal(sent[0].scene_id, 'ionic');
        assert.equal(sent[0].camera_revision, 1);
        assert.ok(Math.abs(eyeX(sent[0]) - 3.9) < 1e-9);
        ack(queue);
        // The settled pointer commit goes out from the callback itself.
        window.__mvGestureKind = 'pointer';
        window.__mvGestureEndedAt = Date.now();
        advance(C.MIN_SPACING_MS);
        const commit = capture({'scene.camera': {eye: {x: 0, y: 0, z: 50}, center: {x: 0, y: 0, z: 0}, up: {x: 0, y: 0, z: 1}}});
        assert.notEqual(commit, 'NO', 'the pointer-up commit was held');
        assert.equal(commit.scene_id, 'ionic');
        assert.equal(window.__mvCaptureDiag.reason, 'pointer-follow-up');
        // While it is in flight, an offscreen follow-up is queued, not sent.
        assert.equal(capture({'scene.camera': {eye: {x: 0, y: 0, z: 60}, center: {x: 0, y: 0, z: 0}, up: {x: 0, y: 0, z: 1}}}), 'NO');
        ack(queue);
        assert.equal(sent.at(-1).relayout['scene.camera'].eye.z, 60, 'the offscreen follow-up was lost');
        """
    )


def test_accepted_camera_book_drops_stale_pending_poses():
    callbacks = CAMERA_CLIENTSIDE.read_text(encoding="utf-8")
    start = callbacks.index("function(data) {")
    end = callbacks.index('Output("fast-view-metadata"', start)
    body = callbacks[start:end]
    book_callback = body[: body.rindex("}") + 1]
    _run_node(
        "const bookSource = " + json.dumps(book_callback) + ";\n" + r"""
        const queue = makeQueue();
        const window = {dash_clientside: {no_update: 'NO'}, __mvCameraCommitQueue: queue};
        const box = {window, Number, String};
        vm.createContext(box);
        const book = vm.runInContext('(' + bookSource + ')', box);
        queue.offer(dotted('a', 3), 'wheel');
        book({scene_id: 'a', camera: {eye: {x: 1, y: 1, z: 1}}, camera_revision: 2, scene_generation: 5});
        advance(5000);
        assert.equal(sent.length, 0, 'the book kept a pose that lost to a newer camera revision');
        assert.equal(window.__mvServerCameraByScene.a.camera_revision, 2);
        """
    )


def test_dotted_spacing_covers_the_server_commit_gate():
    view = CALLBACKS_VIEW.read_text(encoding="utf-8")
    server = re.search(r"_camera_commit_min_interval_s\s*=\s*([0-9.]+)", view)
    client = re.search(r"var MIN_SPACING_MS = ([0-9]+);", COMMIT_JS.read_text(encoding="utf-8"))
    assert server and client
    assert int(client.group(1)) / 1000.0 > float(server.group(1))


def test_capture_store_is_written_through_the_commit_queue():
    source = CAMERA_CLIENTSIDE.read_text(encoding="utf-8")
    assert source.count("return handOff(") == 2
    assert "noteServerCamera" in source
    commit = COMMIT_JS.read_text(encoding="utf-8")
    assert 'set_props(CAPTURE_STORE, {data: capture})' in commit
    assert '"camera-capture-store"' in commit


def test_stalled_capture_aborts_before_latest_pose_is_sent():
    _run_node(
        r"""
        const calls = [];
        const page = {AbortController, AbortSignal, setTimeout: fakeSetTimeout, clearTimeout: fakeClearTimeout,
          fetch(url, init) {
            calls.push(init);
            return new Promise((resolve, reject) => {
              init.signal.addEventListener('abort', () => reject(init.signal.reason), {once: true});
            });
          },
          dash_clientside: {set_props(id, props) { sent.push(props.data); }},
        };
        vm.runInNewContext(source, {window: page, console, Promise, JSON, Math, Date});
        const q = page.__mvCameraCommitQueue;
        assert.ok(q.offer(pose('a', 1), 'now'));
        const parent = new AbortController();
        const init = {signal: parent.signal, body: JSON.stringify({changedPropIds: ['camera-capture-store.data']})};
        const request = page.fetch('/_dash-update-component', init);
        q.offer(pose('a', 2), 'now');
        q.offer(pose('a', 3), 'now');
        advance(C.REQUEST_SETTLE_TIMEOUT_MS);
        assert.ok(calls[0].signal.aborted, 'timed-out fetch was left running');
        assert.equal(parent.signal.aborted, false);
        assert.equal(sent.length, 0, 'abort is not settlement');
        request.catch(error => {
          assert.equal(error.name, 'AbortError');
          advance(C.ACK_DRAIN_MS);
          assert.equal(sent.length, 1);
          assert.equal(eyeX(sent[0]), 3);
          page.fetch('/_dash-update-component', init);
          parent.abort();
          assert.ok(calls[1].signal.aborted, 'lost caller cancellation');
          const other = {signal: new AbortController().signal, body: '{}'};
          page.fetch('/_dash-update-component', other);
          assert.equal(calls[2], other, 'changed an unrelated request');
        });
        """
    )


def test_projection_receipts_share_the_typed_render_in_both_orders():
    callbacks = CAMERA_CLIENTSIDE.read_text(encoding="utf-8")
    start = callbacks.index("function(data) {")
    end = callbacks.index('Output("fast-view-metadata"', start)
    book = callbacks[start:end]
    updates = (ROOT / "frontend/assets/view_updates.js").read_text(encoding="utf-8")
    _run_node(
        "const bookSource = " + json.dumps(book[: book.rindex("}") + 1]) + ";\n"
        + "const updates = " + json.dumps(updates) + ";\n" + r"""
        (async () => {
          for (const bookFirst of [true, false]) {
            const gd = {layout: {meta: {mattervis_render: {scene_id: 'a', scene_generation: 2}}}};
            const calls = [];
            const window = {
              dash_clientside: {no_update: 'NO'},
              MatterVisViewCamera: {
                graph: () => gd,
                applyAsync: async (camera, options) => calls.push(options.camera_version),
              },
              __mvApplyServerCamera: id => calls.push(id),
            };
            const box = vm.createContext({window, console});
            vm.runInContext(updates, box);
            const record = vm.runInContext('(' + bookSource + ')', box);
            const submit = window.MatterVisViewUpdates.submit;
            const camera = {eye:{x:1,y:1,z:1},projection:{type:'orthographic'}};
            const update = {scene_id:'a', scene_generation:2, camera_version:1,
              update_kind:'camera', payload:{camera, command:'projection'}};
            const entry = {scene_id:'a',scene_generation:2,camera_revision:1,camera};
            const save = () => record({...entry, projection_update:update});
            await Promise.all(bookFirst ? [save(), submit(update)] : [submit(update), save()]);
            assert.deepEqual(calls, [1]);
            assert.equal(window.__mvServerCameraByScene.a.camera_revision, 1);
            await record({...entry, camera_revision:2});
            assert.deepEqual(calls, [1,'a']);
          }
        })().catch(error => { console.error(error); process.exitCode = 1; });
        """
    )
