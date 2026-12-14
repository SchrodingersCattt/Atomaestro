"""Dash wiring for source-frame scrubbing and playback.

``frontend/assets/frame_controls.js`` turns slider, number-input, Play and
timer events into at most one outstanding ``source-frame-request``. The
server commits that request with ``set_source_frame`` and acknowledges it.
Nothing here writes the camera, the figure or the poll fence; the committed
structure change reaches the canvas through the render worker and figure
journal like any other structure change.

The panel is refreshed from the backend on a tab change and when the
state-sync probe (``state_sync.py``) finds a value it would change. It
deliberately does not listen to ``agent-state-store``:
that store is written by the commit, and the panel writes the slider the
controller listens to, so the three callbacks would form a dependency cycle.
"""

from __future__ import annotations

from typing import Any

from dash import Input, Output, State, no_update

from .frame_controls import frame_panel_values

_DRIVE_FRAMES_JS = """
function(sliderValue, inputValue, ticks, playClicks, store, request, ack, timerDisabled) {
    var api = window.MatterVisFrameControls;
    if (api) return api.drive(sliderValue, inputValue, store, request, ack, timerDisabled);
    var skip = window.dash_clientside.no_update;
    return [skip, skip, skip];
}
"""

# Single writer for each panel value, in ``frame_panel_values`` order.
PANEL_OUTPUTS = (
    ("source-frame-panel", "hidden"),
    ("source-frame-store", "data"),
    ("source-frame-title", "children"),
    ("source-frame-slider", "max"),
    ("source-frame-slider", "value"),
    ("source-frame-slider", "marks"),
    ("source-frame-input", "max"),
    ("source-frame-input", "value"),
    ("source-frame-status", "children"),
    ("source-frame-play-row", "hidden"),
)


def _message(exc: BaseException) -> str:
    if isinstance(exc, KeyError) and exc.args:
        return str(exc.args[0])
    return str(exc) or type(exc).__name__


def commit_frame_request(backend: Any, request: Any, selected_scene: Any) -> tuple:
    """Commit one browser request; return state, acknowledgement and error text.

    The state is published to ``agent-state-store`` only when the request's
    scene is still the selected tab. The acknowledgement is always returned
    so the browser controller can release its next request.
    """
    if not isinstance(request, dict):
        return no_update, no_update, no_update
    seq = request.get("seq")
    scene_id = str(request.get("scene_id") or "")
    index = request.get("index")
    try:
        state = backend.set_source_frame(index, scene_id=scene_id, broadcast=False)
    except Exception as exc:  # noqa: BLE001 - shown in the panel; the request is released
        message = _message(exc)
        ack = {"seq": seq, "scene_id": scene_id, "ok": False, "error": message}
        return no_update, ack, f"Frame {index} could not be shown: {message}"
    info = backend.source_frame_info(scene_id) or {}
    ack = {
        "seq": seq,
        "scene_id": scene_id,
        "ok": True,
        "index": info.get("index", index),
        "geometry_version": int(state.get("geometry_version", 0) or 0),
    }
    visible = str(selected_scene or "") == scene_id
    return (state if visible else no_update), ack, ""


def _request_pending(request: Any, ack: Any, selected_scene: Any) -> bool:
    """True while this tab's last request has not been acknowledged."""
    if not isinstance(request, dict):
        return False
    if str(request.get("scene_id") or "") != str(selected_scene or ""):
        return False
    acknowledged = ack.get("seq") if isinstance(ack, dict) else None
    try:
        return int(request.get("seq") or 0) > int(acknowledged or 0)
    except (TypeError, ValueError):
        return False


def refresh_frame_panel(
    backend: Any,
    selected_scene: Any,
    shown: Any,
    slider_value: Any = None,
    input_value: Any = None,
    request: Any = None,
    ack: Any = None,
) -> tuple:
    """Panel values for the selected tab, or ``no_update`` when nothing moved.

    While a request for this tab is in flight the slider already shows the
    requested frame; the panel waits for the acknowledgement instead of
    moving it back to the frame that is still committed.
    """
    skip = (no_update,) * len(PANEL_OUTPUTS)
    if _request_pending(request, ack, selected_scene):
        return skip
    info = backend.source_frame_info(selected_scene) if selected_scene else None
    values = frame_panel_values(info)
    index = values[4]
    if values[1] == shown and (info is None or (slider_value == index and input_value == index)):
        return skip
    return values


def register_frame_callbacks(app, backend):
    app.clientside_callback(
        _DRIVE_FRAMES_JS,
        Output("source-frame-request", "data"),
        Output("source-frame-timer", "disabled"),
        Output("source-frame-play", "children"),
        Input("source-frame-slider", "value"),
        Input("source-frame-input", "value"),
        Input("source-frame-timer", "n_intervals"),
        Input("source-frame-play", "n_clicks"),
        State("source-frame-store", "data"),
        State("source-frame-request", "data"),
        State("source-frame-ack", "data"),
        State("source-frame-timer", "disabled"),
        prevent_initial_call=True,
    )

    @app.callback(
        Output("agent-state-store", "data", allow_duplicate=True),
        Output("source-frame-ack", "data"),
        Output("source-frame-error", "children"),
        Input("source-frame-request", "data"),
        State("scene-tabs", "value"),
        prevent_initial_call=True,
    )
    def commit_source_frame_request(request, selected_scene):
        return commit_frame_request(backend, request, selected_scene)

    @app.callback(
        *[Output(component, prop) for component, prop in PANEL_OUTPUTS],
        Input("scene-tabs", "value"),
        Input("state-sync-frames", "data"),
        State("source-frame-store", "data"),
        State("source-frame-slider", "value"),
        State("source-frame-input", "value"),
        State("source-frame-request", "data"),
        State("source-frame-ack", "data"),
        prevent_initial_call=True,
    )
    def refresh_source_frame_panel(
        selected_scene, _tick, shown, slider_value, input_value, request, ack
    ):
        return refresh_frame_panel(
            backend, selected_scene, shown, slider_value, input_value, request, ack
        )


__all__ = [
    "PANEL_OUTPUTS",
    "commit_frame_request",
    "refresh_frame_panel",
    "register_frame_callbacks",
]
