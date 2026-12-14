"""Idle state synchronization: one cheap probe instead of four polls (issue 411).

Four server callbacks used to run on every 500 ms ``agent-state-poll`` tick:
the Dash HTTP figure fallback, the scene-control sync, the source-frame
panel refresh and the extension focus poll. They now have separate wakes.

* ``state-sync-clock`` ticks in the browser. ``frontend/assets/state_sync.js``
  turns a tick into a wake without a server request.
* ``state-sync-figure`` wakes ``deliver_http_fallback``. The browser writes it
  only while the ``mattervis.js`` journal fallback is active, which is the
  existing figure-socket health signal: it is cleared by the first real view
  envelope from the socket, not by the socket opening. A healthy figure
  socket therefore causes no periodic HTTP figure request from Dash.
* ``state-sync-probe`` runs :func:`probe_state_sync`, one small request that
  reads cheap backend state and wakes only the consumers that have work:
  ``agent-state-poll`` (scene controls), ``state-sync-frames`` (source-frame
  panel) and ``state-sync-extension`` (extension focus). With a healthy
  figure socket the browser sends it at most once per second, and at once
  when the socket reports a new server ``version``. Without one it follows
  every clock tick.
* ``agent-state-poll`` keeps its id, so the scene-control sync, the browser
  poll fence and the status bar still recognise a poll. Its own timer is a
  slow reconciliation period; the probe advances ``n_intervals`` when the
  selected scene has a pending snapshot or an unacknowledged control stamp.
  Disabling it still pauses every background state request.
"""

from __future__ import annotations

from typing import Any

from dash import Input, Output, State, dcc, no_update

from .callbacks_frames import refresh_frame_panel
from .scene_controls import (
    _acknowledged_versions_cover,
    _stamp_label_matches,
    _stamp_scene_or_camera_differs,
)

# Browser clock that drives the clientside gate. It is not a request rate.
STATE_SYNC_CLOCK_MS = 500
# Safety reconciliation for the scene-control sync when no probe woke it.
STATE_SYNC_RECONCILE_MS = 30_000

_GATE_JS = """
function(_tick, probe, figure, paused) {
    var api = window.MatterVisStateSync;
    if (api) return api.tick(probe, figure, paused);
    // Asset missing: fall back to the old every-tick cadence, not silence.
    var skip = window.dash_clientside.no_update;
    if (paused) return [skip, skip];
    var at = Date.now();
    return [{n: ((probe && probe.n) || 0) + 1, at: at},
            {n: ((figure && figure.n) || 0) + 1, at: at}];
}
"""


def state_sync_children() -> list:
    """Layout components for the clock, the probe and the per-consumer wakes."""
    return [
        dcc.Interval(id="state-sync-clock", interval=STATE_SYNC_CLOCK_MS, n_intervals=0),
        dcc.Store(id="state-sync-probe", data=None),
        dcc.Store(id="state-sync-figure", data=None),
        dcc.Store(id="state-sync-frames", data=None),
        dcc.Store(id="state-sync-extension", data=None),
        dcc.Interval(id="agent-state-poll", interval=STATE_SYNC_RECONCILE_MS, n_intervals=0),
    ]


def controls_need_sync(backend: Any, scene_id: Any, stamp: Any) -> bool:
    """True when ``sync_agent_state`` would deliver something on a poll.

    Mirrors that callback's poll branches without consuming anything: the
    browser's control stamp is behind the selected scene, or a snapshot is
    queued for that scene (or, with no scene, for any scene).
    """
    scenes = getattr(getattr(backend, "scene_store", None), "scenes", {}) or {}
    if scene_id and scene_id in scenes and stamp is not None:
        state = backend.get_state(scene_id)
        if (
            _stamp_scene_or_camera_differs(stamp, state)
            or not _acknowledged_versions_cover(stamp, state)
            or not _stamp_label_matches(stamp, state)
        ):
            return True
    peeked = backend.peek_pending_state(scene_id) if scene_id else backend.peek_pending_state()
    if not peeked:
        return False
    owner = peeked.get("scene_id")
    return not (scene_id and owner and str(owner) != str(scene_id))


def frames_need_refresh(backend: Any, scene_id: Any, *panel_state: Any) -> bool:
    """True when the source-frame panel would write a value."""
    values = refresh_frame_panel(backend, scene_id, *panel_state)
    return any(value is not no_update for value in values)


def extension_has_event(backend: Any, target: Any) -> bool:
    host = getattr(backend, "_extension_structures", None)
    has_event = getattr(host, "has_event", None)
    return bool(has_event(target)) if callable(has_event) else False


def _bump(previous: Any) -> dict:
    n = previous.get("n", 0) if isinstance(previous, dict) else 0
    try:
        n = int(n or 0)
    except (TypeError, ValueError):
        n = 0
    return {"n": n + 1}


def probe_state_sync(
    backend: Any,
    scene_id: Any,
    stamp: Any,
    polls: Any,
    target: Any,
    frame_store: Any,
    frame_slider: Any,
    frame_input: Any,
    frame_request: Any,
    frame_ack: Any,
    frames_wake: Any,
    extension_wake: Any,
) -> tuple:
    """Wake each consumer that has work; ``no_update`` for the others."""
    try:
        poll_count = int(polls or 0)
    except (TypeError, ValueError):
        poll_count = 0
    sync = controls_need_sync(backend, scene_id, stamp)
    frames = frames_need_refresh(
        backend, scene_id, frame_store, frame_slider, frame_input, frame_request, frame_ack
    )
    extension = extension_has_event(backend, target)
    return (
        poll_count + 1 if sync else no_update,
        _bump(frames_wake) if frames else no_update,
        _bump(extension_wake) if extension else no_update,
    )


def register_state_sync_callbacks(app: Any, backend: Any) -> None:
    app.clientside_callback(
        _GATE_JS,
        Output("state-sync-probe", "data"),
        Output("state-sync-figure", "data"),
        Input("state-sync-clock", "n_intervals"),
        State("state-sync-probe", "data"),
        State("state-sync-figure", "data"),
        State("agent-state-poll", "disabled"),
        prevent_initial_call=True,
    )

    @app.callback(
        Output("agent-state-poll", "n_intervals"),
        Output("state-sync-frames", "data"),
        Output("state-sync-extension", "data"),
        Input("state-sync-probe", "data"),
        State("scene-tabs", "value"),
        State("scene-controls-scene", "children"),
        State("agent-state-poll", "n_intervals"),
        State("extension-browser-target", "data"),
        State("source-frame-store", "data"),
        State("source-frame-slider", "value"),
        State("source-frame-input", "value"),
        State("source-frame-request", "data"),
        State("source-frame-ack", "data"),
        State("state-sync-frames", "data"),
        State("state-sync-extension", "data"),
        prevent_initial_call=True,
    )
    def state_sync_probe(_probe, *states):
        return probe_state_sync(backend, *states)


__all__ = [
    "STATE_SYNC_CLOCK_MS",
    "STATE_SYNC_RECONCILE_MS",
    "controls_need_sync",
    "extension_has_event",
    "frames_need_refresh",
    "probe_state_sync",
    "register_state_sync_callbacks",
    "state_sync_children",
]
