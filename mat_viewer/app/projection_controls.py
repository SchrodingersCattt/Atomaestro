"""Scene-scoped projection radio reconciliation for the Dash callback owner."""

import threading

from dash import no_update

from .camera_helpers import _coerce_projection
from .session_limits import PROJECTION_TICKET_LIMIT, remember_bounded

# Tickets are minted in the browser at pointerdown, one per radio click.
# A slow orthographic commit must not land after the later perspective click.
# Keys are ``_projection_ticket_key``. The table keeps the newest
# ``PROJECTION_TICKET_LIMIT`` keys; a page that reloads uses a new client id.
_TICKET_LOCK = threading.Lock()
_PROJECTION_TICKETS: dict = {}
_PROJECTION_COMMAND_LOCKS = {}


def triggered_component_ids(context):
    """Collect a whole trigger batch, including a simultaneous tab change."""
    triggered_ids = {
        str(item["prop_id"]).split(".")[0]
        for item in getattr(context, "triggered", None) or []
        if isinstance(item, dict) and item.get("prop_id")
    }
    return triggered_ids or {getattr(context, "triggered_id", None)}


def selected_scene_projection(backend, state, scene_tab, *, tab_changed):
    """Read the selected scene's live projection, fencing unrelated stores."""
    if not scene_tab or scene_tab not in backend.scene_store.scenes:
        return no_update
    if not tab_changed and (
        not isinstance(state, dict) or str(state.get("scene_id") or "") != str(scene_tab)
    ):
        return no_update
    # The payload may predate a newer camera command on the same scene.
    live = backend.get_state(scene_tab)
    return _coerce_projection(live.get("projection") or "perspective")


def projection_command(ticket, projection):
    """Return the clicked projection, ticket, generation, and client.

    A ticket store payload wins over the radio value so the command that
    was current at pointerdown is the one the server orders.
    """

    if isinstance(ticket, dict):
        return (
            ticket.get("projection"),
            ticket.get("ticket"),
            ticket.get("scene_generation"),
            ticket.get("client_id"),
        )
    return projection, None, None, None


def click_generation(backend, scene_id, ticket):
    """Return ``(generation, stale)`` for a radio click committed to ``scene_id``.

    Scene generations come from one process-wide counter, so a value only
    compares with the same scene. The click carries the generation and id
    of the scene on the canvas at pointerdown. After a tab switch that
    canvas can still show the previous scene while the selected one builds.
    Such a click is keyed by the selected scene's current generation and is
    not stale. A click from the same scene at another generation is stale:
    that scene was closed and reopened under the same id. A click without a
    canvas id is compared as if it named ``scene_id``.
    """
    if not isinstance(ticket, dict) or ticket.get("scene_generation") in (None, ""):
        return None, False
    clicked = ticket.get("scene_generation")
    current = backend.scene_generation(scene_id)
    canvas = str(ticket.get("scene_id") or "")
    if canvas and canvas != str(scene_id):
        return current, False
    return clicked, str(clicked) != str(current)


def _projection_ticket_key(scene_id, client_id=None, generation=None):
    """``(client_id, scene_id, generation)``, or the scene when both are absent."""
    if client_id or generation not in (None, ""):
        generation_key = "" if generation in (None, "") else str(generation)
        return (str(client_id or ""), str(scene_id), generation_key)
    return str(scene_id)


def accept_projection_ticket(scene_id, ticket, *, client_id=None, generation=None) -> bool:
    """Keep the newest radio click for this tab and scene generation.

    An unversioned caller (tests and server-side projection changes) is
    always accepted and does not erase a browser ticket. An older ticket
    than one already accepted for the same key is ignored; an equal ticket
    is the same click and is accepted. Callers that omit the client and
    generation keep the historical per-scene key, so ticket 2 still
    supersedes ticket 1. A browser tab sends its own client id, so a reload
    or a new tab starts its own counter, and so does a new scene generation.
    """

    if ticket is None or not scene_id:
        return True
    try:
        current = int(ticket)
    except (TypeError, ValueError):
        return True
    key = _projection_ticket_key(scene_id, client_id, generation)
    with _TICKET_LOCK:
        previous = _PROJECTION_TICKETS.get(key)
        if previous is not None and current < previous:
            return False
        remember_bounded(_PROJECTION_TICKETS, key, current, PROJECTION_TICKET_LIMIT)
        return True


def projection_command_lock(scene_id):
    """Serialize ticket acceptance through commit, independently per scene.

    Never wait for a scene lock while holding the registry/ticket lock.
    A newer command matching the pre-commit state must wait for the older
    command, not return as a no-op while that older command can still land.
    """
    key = str(scene_id)
    with _TICKET_LOCK:
        lock = _PROJECTION_COMMAND_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _PROJECTION_COMMAND_LOCKS[key] = lock
    return lock
