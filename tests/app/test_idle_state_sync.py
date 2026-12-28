"""Idle synchronization contract (issue 411, work package 1).

A healthy figure WebSocket must not cause periodic HTTP figure requests,
and the four former ``agent-state-poll`` consumers must not all run on
every tick. The state consumers still get prompt wakes from one cheap
probe, HTTP-only pages still receive frames, and a journal read whose
cursor is already current returns before copying anything.
"""

from __future__ import annotations

import shutil
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from dash import no_update

from _layout_helpers import callback_inputs, callback_outputs, find_component
from mat_viewer.app import ViewerBackend, callbacks_state, create_app
from mat_viewer.app.backend_journal import _JournalBackendMixin
from mat_viewer.app.frame_controls import frame_panel_values
from mat_viewer.app.http_frames import client_http_frame
from mat_viewer.app.scene_controls import _POLL_CLIENT_CONTROL_INDEX
from mat_viewer.app.state_sync import (
    STATE_SYNC_CLOCK_MS,
    STATE_SYNC_RECONCILE_MS,
    controls_need_sync,
    probe_state_sync,
)

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "frontend" / "assets"


# --------------------------------------------------------------------- #
# Wiring                                                                #
# --------------------------------------------------------------------- #


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("MATTERVIS_PREWARM", "0")
    result = create_app(root_dir=str(tmp_path), preset_path=str(tmp_path / "preset.json"))
    yield result
    result.close_extensions()
    result.crystal_backend.close()


def _server_callbacks(app):
    return {
        spec["callback"].__name__: spec
        for spec in app.callback_map.values()
        if "callback" in spec
    }


def test_idle_clock_wakes_no_server_callback_directly(app):
    specs = _server_callbacks(app)
    clock = ("state-sync-clock", "n_intervals")
    assert not any(clock in callback_inputs(spec) for spec in specs.values())
    # The four former tick consumers each have their own wake.
    assert callback_inputs(specs["deliver_http_fallback"]) == {("state-sync-figure", "data")}
    assert ("state-sync-frames", "data") in callback_inputs(specs["refresh_source_frame_panel"])
    assert ("agent-state-poll", "n_intervals") not in callback_inputs(
        specs["refresh_source_frame_panel"]
    )
    assert callback_inputs(specs["extension_focus_poll"]) == {("state-sync-extension", "data")}
    poll = ("agent-state-poll", "n_intervals")
    assert [name for name, spec in specs.items() if poll in callback_inputs(spec)] == [
        "sync_agent_state"
    ]
    # One probe fans out; it writes only the three state wakes.
    assert callback_inputs(specs["state_sync_probe"]) == {("state-sync-probe", "data")}
    assert callback_outputs(specs["state_sync_probe"]) == {
        ("agent-state-poll", "n_intervals"),
        ("state-sync-frames", "data"),
        ("state-sync-extension", "data"),
    }


def test_figure_and_probe_wakes_come_only_from_the_clientside_gate(app):
    for wake in ("state-sync-figure", "state-sync-probe"):
        writers = [
            spec
            for spec in app.callback_map.values()
            if (wake, "data") in callback_outputs(spec)
        ]
        assert len(writers) == 1, wake
        assert "callback" not in writers[0], f"{wake} must be written in the browser"
        assert ("state-sync-clock", "n_intervals") in callback_inputs(writers[0])


def test_layout_declares_a_browser_clock_and_a_slow_reconciliation(app):
    root = app.layout()
    assert find_component(root, "state-sync-clock").interval == STATE_SYNC_CLOCK_MS
    assert find_component(root, "agent-state-poll").interval == STATE_SYNC_RECONCILE_MS
    assert STATE_SYNC_RECONCILE_MS >= 10 * STATE_SYNC_CLOCK_MS
    for wake in ("state-sync-probe", "state-sync-figure", "state-sync-frames", "state-sync-extension"):
        assert find_component(root, wake) is not None


def test_collapsed_server_log_does_not_poll(app):
    """The server log starts collapsed; it polls only while expanded."""
    assert find_component(app.layout(), "perf-log-poll").disabled is True
    spec = _server_callbacks(app)["toggle_perf_log"]
    assert ("perf-log-poll", "disabled") in callback_outputs(spec)
    toggle = spec["callback"].__wrapped__
    expanded, expanded_disabled = toggle(1, "perf-log-panel perf-log-panel--collapsed")
    assert "perf-log-panel--expanded" in expanded and expanded_disabled is False
    collapsed, collapsed_disabled = toggle(2, expanded)
    assert "perf-log-panel--collapsed" in collapsed and collapsed_disabled is True


def test_gate_uses_the_figure_fallback_flag_not_socket_open():
    gate = (ASSETS / "state_sync.js").read_text(encoding="utf-8")
    assert "__mattervisFigureFallbackActive" in gate
    assert "readyState" not in gate
    mattervis = (ASSETS / "mattervis.js").read_text(encoding="utf-8")
    # The existing owner clears the flag on a real view envelope and
    # reports a new server version to the probe.
    assert "window.__mattervisFigureFallbackActive = false;" in mattervis
    assert "MatterVisStateSync.noteServerVersion(p.version)" in mattervis
    for name in ("poll_fence.js", "status_bar.js"):
        assert '"state-sync-"' in (ASSETS / name).read_text(encoding="utf-8"), name


# --------------------------------------------------------------------- #
# Probe: prompt wakes for the three state consumers                     #
# --------------------------------------------------------------------- #


def _drain(backend):
    for scene_id in list(backend.scene_store.scenes):
        backend.pop_pending_state(scene_id)
    backend.pop_pending_state()


def _probe(backend, scene_id, stamp, *, target=None, panel=None, request=None, ack=None):
    if panel is None:
        panel = frame_panel_values(backend.source_frame_info(scene_id))
    return probe_state_sync(
        backend,
        scene_id,
        stamp,
        4,
        target,
        panel[1],
        panel[4],
        panel[4],
        request,
        ack,
        {"n": 2},
        {"n": 7},
    )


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


@pytest.fixture
def scene_sync(tmp_path, monkeypatch):
    backend = ViewerBackend(preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path))
    try:
        scene_id = backend.active_scene_id()
        _drain(backend)
        registry = _CallbackRegistry()
        callbacks_state.register_state_callbacks(registry, backend)
        sync = registry.callbacks["sync_agent_state"]
        _trigger(monkeypatch, "scene-tabs.value")
        initial = sync(None, None, None, scene_id)
        browser = [initial[-4], initial[0], [initial[i] for i in _POLL_CLIENT_CONTROL_INDEX]]
        yield backend, scene_id, sync, browser
    finally:
        backend.close()


def _poll(sync, scene_id, browser, monkeypatch):
    stamp, label, controls = browser
    _trigger(monkeypatch, "agent-state-poll.n_intervals")
    return sync(1, None, None, scene_id, stamp, label, *controls)


def _apply(browser, response):
    stamp, label, controls = browser
    return [
        stamp if response[-4] is no_update else response[-4],
        label if response[0] is no_update else response[0],
        [
            old if response[index] is no_update else response[index]
            for old, index in zip(controls, _POLL_CLIENT_CONTROL_INDEX)
        ],
    ]


def _delivers(response):
    return any(value is not no_update for value in response)


def _settle(sync, scene_id, browser, monkeypatch):
    for _ in range(4):
        response = _poll(sync, scene_id, browser, monkeypatch)
        if not _delivers(response):
            return browser
        browser = _apply(browser, response)
    pytest.fail("acknowledged controls kept being republished")


@pytest.mark.parametrize("broadcast", [True, False])
def test_probe_wakes_scene_controls_exactly_when_a_poll_would_deliver(
    scene_sync, monkeypatch, broadcast
):
    backend, scene_id, sync, browser = scene_sync
    browser = _settle(sync, scene_id, browser, monkeypatch)
    # Idle: nothing queued, the stamp is current. No wake, and a poll would
    # indeed have delivered nothing.
    assert controls_need_sync(backend, scene_id, browser[0]) is False
    assert not _delivers(_poll(sync, scene_id, browser, monkeypatch))

    # An external (Agent/REST) edit. With broadcast it queues a snapshot;
    # without one only the version clocks move past the browser stamp.
    backend.patch_state({"axis_scale": 0.2}, scene_id=scene_id, broadcast=broadcast)
    assert controls_need_sync(backend, scene_id, browser[0]) is True
    response = _poll(sync, scene_id, browser, monkeypatch)
    assert _delivers(response)
    assert response[10] == backend.get_state(scene_id)["axis_scale"]
    browser = _settle(sync, scene_id, _apply(browser, response), monkeypatch)
    assert controls_need_sync(backend, scene_id, browser[0]) is False


def test_probe_leaves_another_scenes_snapshot_queued(scene_sync, monkeypatch):
    backend, scene_id, sync, browser = scene_sync
    browser = _settle(sync, scene_id, browser, monkeypatch)
    other = backend.duplicate_scene(scene_id)["id"]
    backend.set_active_scene(scene_id, broadcast=False)
    _drain(backend)
    browser = _settle(sync, scene_id, browser, monkeypatch)
    backend.patch_state({"axis_scale": 0.25}, scene_id=other, broadcast=True)
    assert controls_need_sync(backend, scene_id, browser[0]) is False
    assert backend.peek_pending_state(other) is not None


def test_idle_probe_wakes_nothing_and_an_edit_wakes_only_the_controls(app):
    backend = app.crystal_backend
    host = backend._extension_structures
    scene_id = backend.active_scene_id()
    target = host.new_target()
    _drain(backend)
    stamp = callbacks_state._scene_controls_stamp(backend.get_state(scene_id))
    assert _probe(backend, scene_id, stamp, target=target) == (no_update,) * 3

    backend.patch_state({"axis_scale": 0.2}, scene_id=scene_id, broadcast=True)
    polls, frames, extension = _probe(backend, scene_id, stamp, target=target)
    assert polls == 5
    assert frames is no_update and extension is no_update


def test_extension_focus_wakes_only_the_extension_poll(app):
    backend = app.crystal_backend
    host = backend._extension_structures
    scene_id = backend.active_scene_id()
    target = host.new_target()
    _drain(backend)
    stamp = callbacks_state._scene_controls_stamp(backend.get_state(scene_id))
    app.extension_context.structures.focus(scene_id, target=target).result(30)
    polls, frames, extension = _probe(backend, scene_id, stamp, target=target)
    assert extension == {"n": 8}
    assert polls is no_update and frames is no_update

    poll = _server_callbacks(app)["extension_focus_poll"]["callback"].__wrapped__
    event = poll(extension, target)
    assert event["extension_focus"] == scene_id
    # Delivered once; the next probe is quiet again.
    assert _probe(backend, scene_id, stamp, target=target) == (no_update,) * 3


@pytest.fixture
def trajectory_app(tmp_path, monkeypatch):
    from ase import Atoms
    from ase.io import write

    monkeypatch.setenv("MATTERVIS_PREWARM", "0")
    path = tmp_path / "dimer.extxyz"
    frames = []
    for index in range(4):
        separation = 1.3 + 0.1 * index
        frames.append(
            Atoms(
                "CC",
                positions=[[1.0, 1.0, 1.0], [1.0 + separation, 1.0, 1.0]],
                cell=[6.0, 6.0, 6.0],
                pbc=True,
            )
        )
    write(path, frames, format="extxyz")
    result = create_app(
        preset_path=str(tmp_path / "preset.json"),
        root_dir=str(tmp_path),
        input_path=str(path),
    )
    yield result
    result.close_extensions()
    result.crystal_backend.close()


def test_external_source_frame_change_wakes_the_frame_panel(trajectory_app):
    backend = trajectory_app.crystal_backend
    scene_id = backend.active_scene_id()
    _drain(backend)
    stamp = callbacks_state._scene_controls_stamp(backend.get_state(scene_id))
    shown = frame_panel_values(backend.source_frame_info(scene_id))
    assert _probe(backend, scene_id, stamp, panel=shown) == (no_update,) * 3

    backend.set_source_frame(2, scene_id=scene_id, broadcast=False)
    _polls, frames, extension = _probe(backend, scene_id, stamp, panel=shown)
    assert frames == {"n": 3}
    assert extension is no_update
    # The woken panel callback then writes the new index.
    assert frame_panel_values(backend.source_frame_info(scene_id))[4] == 2
    # While this page's own request is unacknowledged the panel waits, so
    # the probe does not wake it either.
    request = {"scene_id": scene_id, "index": 3, "seq": 2}
    ack = {"seq": 1, "scene_id": scene_id, "ok": True}
    assert _probe(backend, scene_id, stamp, panel=shown, request=request, ack=ack)[1] is no_update


# --------------------------------------------------------------------- #
# Journal: a current cursor returns before copying                      #
# --------------------------------------------------------------------- #


class _Journal(_JournalBackendMixin):
    def __init__(self, rows):
        self._figure_broadcast_lock = threading.Lock()
        self._figure_broadcasts = rows
        self._figure_broadcast_seq = max(row["figure_seq"] for row in rows)
        self.current = {"scene_generation": 1, "render_revision": 3, "camera_revision": 0}
        self.envelopes = 0
        self.state_reads = 0

    def _journal_envelope(self, payload):
        self.envelopes += 1
        return super()._journal_envelope(payload)

    def get_state(self, scene_id=None):
        self.state_reads += 1
        return dict(self.current, scene_id=scene_id)

    @staticmethod
    def _figure_state_cache_key(state):
        return str(state.get("render_revision"))


def _row(seq, scene_id, render_revision):
    return {
        "type": "figure",
        "figure_seq": seq,
        "scene_id": scene_id,
        "figure": {"data": [], "layout": {}},
        "state": {"scene_generation": 1, "render_revision": render_revision, "camera_revision": 0},
    }


def _journal():
    return _Journal(
        [
            _row(4, "a", 3),
            _row(5, "b", 3),
            _row(6, "a", 2),  # newer but no longer current
            _row(9, "b", 3),
        ]
    )


def test_no_change_journal_read_returns_before_copying_or_reading_state():
    journal = _journal()
    assert journal.latest_figure_broadcast_after("a", 6) is None
    assert journal.latest_figure_broadcast_after("b", 9) is None
    assert journal.latest_figure_broadcast_after("missing", 0) is None
    assert (journal.envelopes, journal.state_reads) == (0, 0)

    event, cursor = client_http_frame(journal, {"a": 6, "b": 9}, "a")
    assert event is None and cursor == {"a": 6, "b": 9}
    assert (journal.envelopes, journal.state_reads) == (0, 0)


def test_cursor_read_matches_the_latest_current_frame():
    journal = _journal()
    # Row 6 is newer than the cursor but stale; row 4 is current but not
    # newer than the cursor. Nothing is delivered, as before.
    assert journal.latest_figure_broadcast_after("a", 4) is None
    assert journal.latest_figure_broadcast("a")["figure_seq"] == 4
    # Below the cursor of the current row, that row is returned.
    assert journal.latest_figure_broadcast_after("a", 3)["figure_seq"] == 4
    assert journal.latest_figure_broadcast_after("b", 5)["figure_seq"] == 9
    # Per-scene, per-client cursors are unchanged by the early return.
    first, cursor = client_http_frame(journal, {}, "b")
    assert first["figure_seq"] == 9 and cursor == {"b": 9}
    other, other_cursor = client_http_frame(journal, {"b": 9}, "a")
    assert other["figure_seq"] == 4 and other_cursor == {"b": 9, "a": 4}


def test_http_only_dash_fallback_still_delivers_the_selected_frame(app):
    """``deliver_http_fallback`` is the Dash half of the HTTP-only path."""
    backend = app.crystal_backend
    scene_id = backend.active_scene_id()
    spec = _server_callbacks(app)["deliver_http_fallback"]
    deliver = spec["callback"].__wrapped__
    row = {
        "type": "figure",
        "figure_seq": 1,
        "scene_id": scene_id,
        "figure": {"data": [], "layout": {}},
        "state": None,
    }
    with backend._figure_broadcast_lock:
        backend._figure_broadcast_seq = max(int(backend._figure_broadcast_seq), 1)
        backend._figure_broadcasts.append(row)
    event, cursor = deliver({"n": 1}, {}, {"scene_id": scene_id})
    assert event["figure_seq"] == 1 and cursor == {scene_id: 1}
    # The same browser cursor does not receive it twice.
    assert deliver({"n": 2}, cursor, {"scene_id": scene_id}) == (no_update, no_update)


# --------------------------------------------------------------------- #
# Browser gate (Node contract)                                          #
# --------------------------------------------------------------------- #

_GATE_HARNESS = r"""
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const source = fs.readFileSync(process.argv[1], 'utf8');
let now = 100000;
const setProps = [];
const sentinel = {};
const win = {
  dash_clientside: {no_update: '__nu__', set_props(id, props) { setProps.push([id, props]); }},
  document: {getElementById(id) { return id === 'state-sync-sentinel' ? sentinel : null; }},
};
win.window = win;
const sandbox = {window: win, Date: {now: () => now}};
vm.createContext(sandbox);
vm.runInContext(source, sandbox);
const api = win.MatterVisStateSync;
function run(ticks, paused) {
  const counts = {probe: 0, figure: 0};
  let probe = null, figure = null;
  for (let i = 0; i < ticks; i += 1) {
    now += 500;
    const out = api.tick(probe, figure, paused);
    if (out[0] !== '__nu__') { counts.probe += 1; probe = out[0]; }
    if (out[1] !== '__nu__') { counts.figure += 1; figure = out[1]; }
  }
  return counts;
}
"""


def _run_gate(program: str) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed to execute the frontend regression")
    result = subprocess.run(
        [node, "-e", _GATE_HARNESS + "\n" + program, str(ASSETS / "state_sync.js")],
        capture_output=True,
        check=False,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_healthy_socket_idle_sends_no_figure_fallback_and_one_probe_per_second():
    _run_gate(r"""
win.__mattervisFigureFallbackActive = false;
const minute = run(120);
assert.equal(minute.figure, 0, 'healthy WS must not wake the HTTP figure fallback');
assert.ok(minute.probe >= 59 && minute.probe <= 61, 'probe at most 1/s: ' + minute.probe);
""")


def test_http_only_keeps_the_figure_fallback_and_the_tick_cadence():
    _run_gate(r"""
win.__mattervisFigureFallbackActive = true;
const minute = run(120);
assert.equal(minute.figure, 120);
assert.equal(minute.probe, 120);
// The first real view envelope clears the flag; the Dash fallback stops
// on the next tick and no second loop keeps running.
win.__mattervisFigureFallbackActive = false;
const after = run(20);
assert.equal(after.figure, 0);
""")


def test_paused_poll_pauses_every_background_wake():
    _run_gate(r"""
win.__mattervisFigureFallbackActive = true;
assert.deepEqual(JSON.parse(JSON.stringify(run(10, true))), {probe: 0, figure: 0});
""")


def test_paused_poll_holds_a_version_wake_until_polling_resumes():
    _run_gate(r"""
win.__mattervisFigureFallbackActive = false;
api.tick(null, null, true);
assert.equal(api.noteServerVersion(11), true);
assert.equal(setProps.length, 0, 'a paused poll sent a probe for a new server version');
const resumed = api.tick(null, null, false);
assert.notEqual(resumed[0], '__nu__', 'the version noted while paused was dropped');
assert.equal(resumed[1], '__nu__');
assert.equal(api.noteServerVersion(11), false);
assert.equal(setProps.length, 0);
""")


def test_server_version_change_probes_at_once_and_is_coalesced():
    _run_gate(r"""
win.__mattervisFigureFallbackActive = false;
run(4);
now += 600;
assert.equal(api.noteServerVersion(7), true);
assert.equal(setProps.length, 1);
assert.equal(setProps[0][0], 'state-sync-probe');
// The same version is not a change.
assert.equal(api.noteServerVersion(7), false);
assert.equal(setProps.length, 1);
// A second change inside the coalescing window waits for the next tick,
// which then probes even though a full second has not passed.
now += 100;
assert.equal(api.noteServerVersion(8), true);
assert.equal(setProps.length, 1);
now += 200;
const out = api.tick(null, null, false);
assert.notEqual(out[0], '__nu__');
assert.equal(out[1], '__nu__');
// Without the layout sentinel nothing is written through set_props.
win.document = {getElementById() { return null; }};
now += 2000;
api.noteServerVersion(9);
assert.equal(setProps.length, 1);
""")


def test_axis_edit_publishes_once_per_browser_without_refilling_display(scene_sync, monkeypatch):
    backend, scene_id, sync, browser = scene_sync
    stamp, label, controls = _settle(sync, scene_id, browser, monkeypatch)
    backend.patch_state({"axis_scale": 0.19}, scene_id=scene_id, broadcast=True)
    _trigger(monkeypatch, "agent-state-poll.n_intervals")
    for client in ("external-a", "external-b"):
        assert controls_need_sync(backend, scene_id, stamp)
        result = sync(1, None, None, scene_id, stamp, label, *controls, 0, client)
        assert result[10] == result[-3]["axis_scale"] == 0.19
        assert result[1] is no_update and result[2] is no_update
        assert result[-2] is no_update
        assert not controls_need_sync(backend, scene_id, result[-4])


def test_live_poll_leaves_a_newer_broadcast_queued(scene_sync, monkeypatch):
    backend, scene_id, sync, browser = scene_sync
    stamp, label, controls = _settle(sync, scene_id, browser, monkeypatch)
    backend.patch_state({"axis_scale": 0.19}, scene_id=scene_id, broadcast=True)
    claim = callbacks_state.claim_poll_publish

    def publish_then_edit(*args, **kwargs):
        accepted = claim(*args, **kwargs)
        backend.patch_state({"axis_scale": 0.12}, scene_id=scene_id, broadcast=True)
        return accepted

    monkeypatch.setattr(callbacks_state, "claim_poll_publish", publish_then_edit)
    _trigger(monkeypatch, "agent-state-poll.n_intervals")
    result = sync(1, None, None, scene_id, stamp, label, *controls, 0, "racing-poll")
    assert result[10] == 0.19
    assert backend.peek_pending_state(scene_id)["axis_scale"] == 0.12
    assert controls_need_sync(backend, scene_id, result[-4])
