"""Scene-scoped projection radio reconciliation for the Dash callback owner."""

import threading

from dash import no_update

from .camera_helpers import _coerce_projection
from .session_limits import PROJECTION_TICKET_LIMIT, remember_bounded

# Tickets are minted in the browser at pointerdown, one per radio click.
# A slow orthographic commit must not land after the later perspective click.
# Keys are ``_projection_ticket_key``. The table keeps the newest
# ``PROJECTION_TICKET_LIMIT`` keys; a page that reloads uses a new client id.
# The value is ``(ticket, projection or None)``. The projection is only the
# click remembered until that commit settles; acceptance uses the ticket.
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
    # A click recorded before that command commits is the radio to show.
    live = backend.get_state(scene_tab)
    chosen = _coerce_projection(live.get("projection") or "orthographic")
    return pending_projection(
        scene_tab,
        chosen,
        generation=live.get("scene_generation"),
    )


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


def _ticket_of(value):
    if isinstance(value, tuple):
        return value[0]
    return value


def _choice_of(value):
    if isinstance(value, tuple) and len(value) > 1:
        return value[1]
    return None


def _scene_of(key) -> str:
    if isinstance(key, tuple) and len(key) >= 2:
        return str(key[1])
    return str(key)


def _generation_of(key):
    if isinstance(key, tuple) and len(key) >= 3:
        return key[2]
    return None


def accept_projection_ticket(
    scene_id, ticket, *, client_id=None, generation=None, projection=None
) -> bool:
    """Keep the newest radio click for this tab and scene generation.

    An unversioned caller (tests and server-side projection changes) is
    always accepted and does not erase a browser ticket. An older ticket
    than one already accepted for the same key is ignored; an equal ticket
    is the same click and is accepted. Callers that omit the client and
    generation keep the historical per-scene key, so ticket 2 still
    supersedes ticket 1. A browser tab sends its own client id, so a reload
    or a new tab starts its own counter, and so does a new scene generation.

    ``projection``, when passed, is remembered on that same key until the
    commit settles. Remembering the click does not accept a second ticket.
    """

    if ticket is None or not scene_id:
        return True
    try:
        current = int(ticket)
    except (TypeError, ValueError):
        return True
    key = _projection_ticket_key(scene_id, client_id, generation)
    chosen = _coerce_projection(projection) if projection else None
    with _TICKET_LOCK:
        previous_value = _PROJECTION_TICKETS.get(key)
        previous = _ticket_of(previous_value)
        if previous is not None and current < previous:
            return False
        if chosen is None and previous == current:
            chosen = _choice_of(previous_value)
        remember_bounded(
            _PROJECTION_TICKETS, key, (current, chosen), PROJECTION_TICKET_LIMIT
        )
        return True


def clear_remembered_projection(
    scene_id, ticket=None, *, client_id=None, generation=None
) -> None:
    """Drop a click's projection once its commit has settled.

    The accepted ticket number stays, so an older click still loses.
    """
    key = _projection_ticket_key(scene_id, client_id, generation)
    try:
        current = None if ticket is None else int(ticket)
    except (TypeError, ValueError):
        current = None
    with _TICKET_LOCK:
        value = _PROJECTION_TICKETS.get(key)
        if value is None:
            return
        stored = _ticket_of(value)
        if current is not None and stored is not None and stored != current:
            return
        if stored is None:
            return
        _PROJECTION_TICKETS[key] = (stored, None)


def _best_remembered(scene_id, client_id=None, generation=None):
    """Newest uncommitted projection for this scene. Caller holds the lock."""
    exact_key = _projection_ticket_key(scene_id, client_id, generation)
    exact_choice = _choice_of(_PROJECTION_TICKETS.get(exact_key))
    if exact_choice:
        return exact_choice, exact_key
    wanted = None if generation in (None, "") else str(generation)
    best_ticket = None
    best = (None, None)
    for key, value in _PROJECTION_TICKETS.items():
        if _scene_of(key) != str(scene_id):
            continue
        key_generation = _generation_of(key)
        if wanted is not None and key_generation not in (None, "", wanted):
            continue
        if client_id and isinstance(key, tuple) and key[0] not in ("", str(client_id)):
            continue
        choice = _choice_of(value)
        if not choice:
            continue
        ticket = _ticket_of(value)
        if ticket is None:
            ticket = -1
        if best_ticket is None or ticket >= best_ticket:
            best_ticket = ticket
            best = (choice, key)
    return best


def pending_projection(
    scene_id, live_projection: str, *, client_id=None, generation=None
) -> str:
    """Return a click the live scene has not stored yet."""
    live = _coerce_projection(live_projection or "orthographic")
    with _TICKET_LOCK:
        choice, key = _best_remembered(scene_id, client_id, generation)
        if not choice:
            return live
        chosen = _coerce_projection(choice)
        if chosen == live and key is not None:
            stored = _ticket_of(_PROJECTION_TICKETS.get(key))
            if stored is not None:
                _PROJECTION_TICKETS[key] = (stored, None)
            return live
        return chosen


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
