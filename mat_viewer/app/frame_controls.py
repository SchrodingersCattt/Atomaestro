"""Left-panel controls for the source frame a scene shows.

The panel is mounted for every scene so its callbacks always have their
components, and is hidden unless the scene shows a multi-frame source.
Indices are the 0-based source indices used by ``--frame`` and the
``set_source_frame`` intent. Mercury documents get a structure selector
without Play: their stored structures are document entries, not a time
series.
"""

from __future__ import annotations

from typing import Any, Optional

from dash import dcc, html

# Fixed playback tick. Playback asks for the next frame only after the
# previous one is committed and drawn, so a slow frame lowers the rate.
SOURCE_FRAME_PLAYBACK_INTERVAL_MS = 500


def playback_rate_text(interval_ms: float = SOURCE_FRAME_PLAYBACK_INTERVAL_MS) -> str:
    return f"Up to {1000.0 / float(interval_ms):g} frames/s"


def frame_panel_title(info: Optional[dict[str, Any]]) -> str:
    if info and info.get("kind") == "document":
        return "Stored structure"
    return "Trajectory frame"


def frame_status_text(info: Optional[dict[str, Any]]) -> str:
    """One line naming the 0-based index, the count and any source time."""
    if not info:
        return ""
    index = int(info.get("index") or 0)
    count = int(info.get("count") or 0)
    if info.get("kind") == "document":
        return f"Index {index} · {count} stored structures, in document order (not a time series)"
    parts = [f"Index {index}", f"{count} frames"]
    time = info.get("time")
    if isinstance(time, dict) and time.get("label"):
        parts.append(str(time["label"]))
    elif info.get("step") is not None:
        parts.append(f"step {info['step']}")
    else:
        parts.append("no time recorded in the source")
    return " · ".join(parts)


def frame_store_payload(info: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Browser copy of the committed frame: scene, index, count and kind."""
    if not info:
        return None
    return {
        "scene_id": str(info["scene_id"]),
        "index": int(info["index"]),
        "count": int(info["count"]),
        "kind": str(info["kind"]),
    }


def frame_panel_values(info: Optional[dict[str, Any]]) -> tuple:
    """Panel values in the order of ``callbacks_frames.PANEL_OUTPUTS``."""
    count = int(info["count"]) if info else 1
    index = int(info["index"]) if info else 0
    last = max(count - 1, 0)
    return (
        info is None,
        frame_store_payload(info),
        frame_panel_title(info),
        max(last, 1),
        index,
        {0: "0", last: str(last)} if last else {0: "0"},
        last,
        index,
        frame_status_text(info),
        not (info and info.get("kind") == "trajectory"),
    )


def build_frame_controls(backend: Any, first_state: dict[str, Any]):
    info = backend.source_frame_info(first_state.get("scene_id"))
    (
        hidden,
        store,
        title,
        slider_max,
        slider_value,
        marks,
        input_max,
        input_value,
        status,
        play_hidden,
    ) = frame_panel_values(info)
    return html.Div(
        [
            html.Label(
                title,
                id="source-frame-title",
                htmlFor="source-frame-input",
                className="panel-section-label",
            ),
            html.Div(
                [
                    html.Div(
                        [
                            html.Button(
                                "Play",
                                id="source-frame-play",
                                n_clicks=0,
                                className="source-frame-play",
                                title="Play forward through the source frames. "
                                "Each frame waits until the previous one is drawn.",
                            ),
                            html.Span(playback_rate_text(), className="source-frame-rate"),
                        ],
                        id="source-frame-play-row",
                        className="source-frame-play-row",
                        hidden=play_hidden,
                    ),
                    dcc.Input(
                        id="source-frame-input",
                        type="number",
                        min=0,
                        max=input_max,
                        step=1,
                        value=input_value,
                        debounce=True,
                        className="source-frame-input",
                    ),
                ],
                className="source-frame-row",
            ),
            dcc.Slider(
                id="source-frame-slider",
                min=0,
                max=slider_max,
                step=1,
                value=slider_value,
                marks=marks,
                updatemode="mouseup",
                tooltip={"placement": "bottom", "always_visible": False},
            ),
            html.Div(status, id="source-frame-status", className="source-frame-status"),
            html.Div(id="source-frame-error", className="source-frame-error", role="alert"),
            dcc.Store(id="source-frame-store", data=store),
            dcc.Store(id="source-frame-request", data=None),
            dcc.Store(id="source-frame-ack", data=None),
            dcc.Interval(
                id="source-frame-timer",
                interval=SOURCE_FRAME_PLAYBACK_INTERVAL_MS,
                n_intervals=0,
                disabled=True,
            ),
        ],
        id="source-frame-panel",
        className="source-frame-panel",
        hidden=hidden,
    )


__all__ = [
    "SOURCE_FRAME_PLAYBACK_INTERVAL_MS",
    "build_frame_controls",
    "frame_panel_title",
    "frame_panel_values",
    "frame_status_text",
    "frame_store_payload",
    "playback_rate_text",
]
