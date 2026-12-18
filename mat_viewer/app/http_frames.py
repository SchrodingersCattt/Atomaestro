"""Per-scene HTTP figure fallback for the Dash view callbacks."""

from __future__ import annotations


def client_http_frame(backend, cursor, scene_id):
    """Return the selected scene's newest frame once for this cursor.

    The cursor is browser state, keyed by scene id. One client's sequence
    cannot hide a frame from another client, and a higher sequence on scene
    A cannot hide an older sequence that still belongs to scene B.

    The cursor is compared with that scene's journal rows first. When no
    row is newer, the backend returns before copying an envelope or reading
    scene state (``latest_figure_broadcast_after``).
    """
    stored = dict(cursor) if isinstance(cursor, dict) else {}
    if not scene_id:
        return None, stored
    key = str(scene_id)
    seen = int(stored.get(key) or 0)
    reader = getattr(backend, "latest_figure_broadcast_after", None)
    if callable(reader):
        event = reader(key, seen)
    else:
        event = backend.latest_figure_broadcast(key)
    if not event:
        return None, stored
    seq = int(event.get("figure_seq") or 0)
    if seen >= seq:
        return None, stored
    stored[key] = seq
    return event, stored


def register_mounted_figure_info(app):
    """Keep the browser's figure stamp available without uploading traces."""
    from dash import Input, Output

    # Neither the tab switch nor fragment clicks need traces or embedded
    # PNGs. Snapshot just the fields consumed by the two server callbacks.
    app.clientside_callback(
        """
        function(figure) {
            const layout = (figure && figure.layout) || {};
            const scene = layout.scene || {};
            const meta = layout.meta;
            return {layout: {
                meta: typeof meta === "string" ? meta : {
                    mattervis_render: meta && meta.mattervis_render
                },
                scene: {camera: scene.camera, uirevision: scene.uirevision}
            }};
        }
        """,
        Output("mounted-figure-info", "data"),
        Input("crystal-graph", "figure"),
    )
