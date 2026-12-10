"""Scene-scoped projection radio reconciliation for the Dash callback owner."""

import threading

from dash import no_update

from .camera_helpers import _coerce_projection

# Tickets are minted in the browser at pointerdown, one per radio click.
# A slow orthographic commit must not land after the later perspective click.
_TICKET_LOCK = threading.Lock()
_PROJECTION_TICKETS: dict[str, int] = {}
_PENDING_PROJECTION: dict[str, tuple] = {}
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
    chosen = _coerce_projection(live.get("projection") or "perspective")
    return pending_projection(scene_tab, chosen)


def projection_command(ticket, projection):
    """Return the clicked projection and its ticket.

    A ticket store payload wins over the radio value so the command that
    was current at pointerdown is the one the server orders.
    """

    if isinstance(ticket, dict):
        return ticket.get("projection"), ticket.get("ticket")
    return projection, None


def _ticket_number(ticket):
    if ticket is None:
        return None
    try:
        return int(ticket)
    except (TypeError, ValueError):
        return None


def note_projection_intent(scene_id, ticket, projection) -> bool:
    """Remember a click before its camera commit finishes.

    Hydration that runs during that commit reads this choice. An older
    ticket than one already accepted for the scene is ignored.
    """
    if not scene_id or not projection:
        return False
    chosen = _coerce_projection(projection)
    current = _ticket_number(ticket)
    key = str(scene_id)
    with _TICKET_LOCK:
        previous = _PROJECTION_TICKETS.get(key)
        if current is not None and previous is not None and current < previous:
            return False
        if current is not None:
            _PROJECTION_TICKETS[key] = current
        _PENDING_PROJECTION[key] = (current, chosen)
        return True


def release_projection_intent(scene_id, ticket=None) -> None:
    """Drop a pending click once its commit has settled."""
    key = str(scene_id or "")
    current = _ticket_number(ticket)
    with _TICKET_LOCK:
        pending = _PENDING_PROJECTION.get(key)
        if not pending:
            return
        if current is not None and pending[0] is not None and pending[0] != current:
            return
        del _PENDING_PROJECTION[key]


def pending_projection(scene_id, live_projection: str) -> str:
    """Return a click the live scene has not stored yet."""
    key = str(scene_id or "")
    live = _coerce_projection(live_projection or "perspective")
    with _TICKET_LOCK:
        pending = _PENDING_PROJECTION.get(key)
        if not pending:
            return live
        chosen = _coerce_projection(pending[1])
        if chosen == live:
            del _PENDING_PROJECTION[key]
            return live
        return chosen


def accept_projection_ticket(scene_id, ticket) -> bool:
    """Keep the newest radio click for this scene.

    An unversioned caller (tests and server-side projection changes) is
    always accepted and does not erase a browser ticket. An older ticket
    than one already accepted for the scene is ignored.
    """

    if ticket is None or not scene_id:
        return True
    try:
        current = int(ticket)
    except (TypeError, ValueError):
        return True
    key = str(scene_id)
    with _TICKET_LOCK:
        previous = _PROJECTION_TICKETS.get(key)
        if previous is not None and current < previous:
            return False
        _PROJECTION_TICKETS[key] = current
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
