"""Per-scene HTTP figure fallback for the Dash view callbacks."""

from __future__ import annotations


def client_http_frame(backend, cursor, scene_id):
    """Return the selected scene's newest frame once for this cursor.

    The cursor is browser state, keyed by scene id. One client's sequence
    cannot hide a frame from another client, and a higher sequence on scene
    A cannot hide an older sequence that still belongs to scene B.
    """
    stored = dict(cursor) if isinstance(cursor, dict) else {}
    if not scene_id:
        return None, stored
    event = backend.latest_figure_broadcast(str(scene_id))
    if not event:
        return None, stored
    seq = int(event.get("figure_seq") or 0)
    key = str(scene_id)
    if int(stored.get(key) or 0) >= seq:
        return None, stored
    stored[key] = seq
    return event, stored
