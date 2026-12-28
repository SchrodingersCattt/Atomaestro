"""Sidebar presentation and browser acknowledgements for scene synchronization."""
from __future__ import annotations

import json
import threading
import time
from functools import wraps

from dash import Input, Output, callback_context, dcc, html, no_update

from .display_controls import visible_display_options
from ..properties import web_colormap_options
from ..render.ortep_policy import (
    FLAT_DISPLAY_HYDROGEN_RADIUS_A,
    resolve_adp_mode,
)

# Drawn when the size mode is unset or fixed-radius H/D is chosen.
# The same historical display radius the flat figure uses. Not a measured ADP.
DEFAULT_FIXED_HYDROGEN_RADIUS = FLAT_DISPLAY_HYDROGEN_RADIUS_A


def displayed_hydrogen_radius(state) -> float | None:
    """Radius shown in the fixed-H control.

    Other size modes leave the field empty so a stored absence is not
    presented as 0.15 Å. Fixed mode shows the radius that will be drawn,
    including the 0.15 Å display default.
    """
    mode = resolve_adp_mode(
        state.get("ortep_adp_mode"), state.get("ortep_hydrogen_radius")
    )
    if mode != "fixed_hydrogen_radius":
        return None
    radius = state.get("ortep_hydrogen_radius")
    return DEFAULT_FIXED_HYDROGEN_RADIUS if not radius else float(radius)


# Runs in the browser: a tab switch refills the checklist and must not
# spend a server request on this gate (issue 411).
PERIODIC_OPACITY_GATE_JS = (
    "function(selected) { return (selected || []).indexOf('on') < 0; }"
)


def register_periodic_fade_controls(app) -> None:
    """Disable the tip slider unless outward periodic fade is on."""
    if not hasattr(app, "clientside_callback"):
        return
    app.clientside_callback(
        PERIODIC_OPACITY_GATE_JS,
        Output("periodic-bond-opacity", "disabled"),
        Input("fade-periodic-bonds", "value"),
        prevent_initial_call=True,
    )


def fade_periodic_checklist(state) -> list[str]:
    """Checklist value for the outward periodic-bond fade control.

    Shows the resolved switch (checked when the fade is drawn), so an unset
    value reads as on for ordinary scenes and off for a strict cell.
    """
    from .display_controls import resolved_periodic_fade

    return ["on"] if resolved_periodic_fade(state) else []


def displayed_periodic_bond_opacity(state) -> float:
    """Tip opacity shown on the periodic-bond fade slider.

    A missing value is the display default, fully transparent at the tip.
    """
    raw = state.get("periodic_bond_opacity")
    return 0.0 if raw is None else float(raw)


# Clocks that move when a server edit is committed. A poll may publish
# that edit. The same clocks staying put means the browser is ahead of
# the server (an in-flight control edit) and must not be overwritten.
_STATE_VERSION_KEYS = (
    "geometry_version",
    "display_version",
    "camera_version",
    "render_revision",
)

# Editable sidebar values, in the order ``sync_agent_state`` reads them.
# Indices match ``scene_control_outputs`` (the rename box is handled
# separately and is not in this list).
_POLL_CLIENT_CONTROL_INDEX = (
    1,  # display-mode-selector
    2,  # display-options
    3,  # atom-scale-slider
    4,  # bond-radius-slider
    5,  # minor-opacity-slider
    6,  # material-selector
    7,  # style-selector
    8,  # disorder-selector
    9,  # ortep-mode-selector
    10,  # axis-scale-slider
    11,  # topology-site-index
    12,  # topology-toggle
    14,  # property-field-selector value
    15,  # property-reduction-selector
    16,  # property-component-input
    18,  # property-colormap-input value
    19,  # property-range-mode
    20,  # property-range-min
    21,  # property-range-max
    22,  # property-center-input
    23,  # property-nan-color-input
    24,  # property-colorbar-toggle
    25,  # ortep-adp-selector
    26,  # ortep-radius-input
    27,  # fade-periodic-bonds
    28,  # periodic-bond-opacity
)

# Selections whose option lists can change between structures. A tab switch
# always sends them, even when the browser shows an equal value, so the value
# never arrives without options that contain it.
_SWITCH_ALWAYS_SENT_SELECTIONS = (
    11,  # topology-site-index value (options from refresh_fragment_options)
    14,  # property-field-selector value (options at 13)
    18,  # property-colormap-input value (options at 17)
)

# Position of the display checklist inside the poll-control tuple.
_DISPLAY_OPTIONS_CONTROL = _POLL_CLIENT_CONTROL_INDEX.index(2)

# A single Dash request can carry the poll interval and a tab click.
# The tab is the user's scene intent; the poll must not win that batch.
_SYNC_TRIGGER_PRIORITY = (
    "scene-tabs",
    "native-upload-sync",
    "display-defaults-btn",
    "agent-state-poll",
)


def _scene_control_values(state, *, property_options=(), visible_range=None):
    """Present editable values consistently in the layout and its browser ack."""
    property_payload = state.get("atom_property_color") or {}
    property_range = property_payload.get("value_range")
    if visible_range is None:
        visible_range = property_range
    active_colormap = property_payload.get("colormap", "viridis")
    return (
        state.get("scene_label") or state["structure"],
        state["display_mode"],
        visible_display_options(state.get("display_mode"), state.get("display_options")),
        state["atom_scale"],
        state["bond_radius"],
        state["minor_opacity"],
        state.get("material", "mesh"),
        state.get("style", "ball_stick"),
        state.get("disorder", "opacity"),
        state.get("ortep_mode", "ortep_axes"),
        state["axis_scale"],
        state["topology_site_index"],
        ["enabled"] if state.get("topology_enabled", False) else [],
        property_options,
        list(property_payload.get("fields") or []),
        property_payload.get("reduction", "auto"),
        property_payload.get("component"),
        web_colormap_options(active_colormap),
        active_colormap,
        "manual" if property_range is not None else "auto",
        None if visible_range is None else visible_range[0],
        None if visible_range is None else visible_range[1],
        property_payload.get("center"),
        str(property_payload.get("nan_color", "#BDBDBD"))[:7],
        ["show"] if property_payload.get("show_colorbar", True) else [],
        resolve_adp_mode(state.get("ortep_adp_mode"), state.get("ortep_hydrogen_radius")),
        displayed_hydrogen_radius(state),
        fade_periodic_checklist(state),
        displayed_periodic_bond_opacity(state),
    )


def _scene_controls_stamp(state, values=None, *, visible_range=None):
    values = values if values is not None else _scene_control_values(
        state, visible_range=visible_range
    )
    payload = {
        "scene_id": str(state.get("scene_id") or ""),
        "scene_label": values[0],
        "camera_revision": int(state.get("camera_revision", 0) or 0),
        "controls": [values[index] for index in _POLL_CLIENT_CONTROL_INDEX],
    }
    for key in _STATE_VERSION_KEYS:
        payload[key] = int(state.get(key, 0) or 0)
    return json.dumps(payload, sort_keys=True)


def _parse_controls_stamp(stamp):
    if not isinstance(stamp, str) or not stamp:
        return None
    try:
        parsed = json.loads(stamp)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _preferred_sync_trigger(triggered) -> str | None:
    """Pick the sync branch when several inputs fire in one request."""
    names = []
    for item in triggered or []:
        prop_id = item.get("prop_id") if isinstance(item, dict) else None
        if not prop_id:
            continue
        names.append(str(prop_id).split(".", 1)[0])
    for name in _SYNC_TRIGGER_PRIORITY:
        if name in names:
            return name
    return names[0] if names else None


def _stamp_scene_or_camera_differs(stamp, state) -> bool:
    """True when the browser has not acknowledged this scene or camera command.

    Display and geometry clocks also live in the stamp so a poll can tell
    an external edit from an in-flight keystroke. Those clocks must not by
    themselves force a full control rewrite.
    """
    parsed = _parse_controls_stamp(stamp)
    if parsed is None:
        return stamp is not None and stamp != _scene_controls_stamp(state)
    scene_matches = str(parsed.get("scene_id") or "") == str(state.get("scene_id") or "")
    try:
        acknowledged = int(parsed.get("camera_revision", 0) or 0)
        current = int(state.get("camera_revision", 0) or 0)
    except (TypeError, ValueError):
        return True
    return not (scene_matches and acknowledged == current)


def _stamp_scene_matches(stamp, scene_id) -> bool:
    parsed = _parse_controls_stamp(stamp)
    if parsed is None or "scene_id" not in parsed:
        return False
    return str(parsed.get("scene_id") or "") == str(scene_id or "")


def _stamp_label_matches(stamp, state) -> bool:
    parsed = _parse_controls_stamp(stamp)
    return parsed is not None and parsed.get("scene_label") == (
        state.get("scene_label") or state.get("structure")
    )


def _acknowledged_versions_cover(stamp, state) -> bool:
    """True when the browser ack is not older than ``state``.

    A legacy stamp that only names the scene and camera has no version
    clocks. Treat that as "write the controls" so an external edit still
    lands. Once the stamp carries clocks, an equal-or-newer ack means the
    server has not moved and differing controls are in-flight edits.
    """
    parsed = _parse_controls_stamp(stamp)
    if parsed is None or not any(key in parsed for key in _STATE_VERSION_KEYS):
        return False
    try:
        return not any(
            int(state.get(key, 0) or 0) > int(parsed.get(key, 0) or 0)
            for key in _STATE_VERSION_KEYS
        )
    except (TypeError, ValueError):
        return False


def _control_values_match(client, server) -> bool:
    if isinstance(client, (list, tuple)) or isinstance(server, (list, tuple)):
        return list(client or []) == list(server or [])
    return client == server


def _callback_trigger_ids() -> set[str]:
    """Component ids that fired this request.

    Capture tests replace ``callbacks_state.callback_context``. The live
    app uses Dash's context, which that module imports under the same name.
    """
    contexts = [callback_context]
    try:
        from . import callbacks_state

        contexts.append(getattr(callbacks_state, "callback_context", None))
    except Exception:
        pass
    ids: set[str] = set()
    for context in contexts:
        try:
            triggered = getattr(context, "triggered", None) or []
        except Exception:
            continue
        for item in triggered:
            if isinstance(item, dict):
                ids.add(str(item.get("prop_id", "")).split(".", 1)[0])
    return ids


def capture_sidebar_edits(backend):
    """Rebase the complete Dash input batch onto the current sidebar before capture."""

    def decorate(capture):
        @wraps(capture)
        def submit(scene_id, *args, **kwargs):
            count = len(_POLL_CLIENT_CONTROL_INDEX)
            stamp = args[count] if len(args) > count else kwargs.get("controls_scene_id")
            previous = _parse_controls_stamp(stamp) or {}
            acknowledged = previous.get("controls")
            if (
                len(args) < count or not isinstance(acknowledged, list)
                or len(acknowledged) != count or previous.get("scene_id") != scene_id
                or scene_id not in backend.scene_store.scenes
            ):
                return capture(scene_id, *args, **kwargs)

            received = args[:count]
            edited = [
                not _control_values_match(value, base) for value, base in zip(received, acknowledged)
            ]
            # The stamp stores the visible checklist and can lag the server.
            # A checklist click that returns to that stamp is still submitted
            # when every submitted token is stored and the store has one more.
            # The sidebar stamp's display version, not this trigger, decides
            # whether that subset is the user's uncheck or a stale echo. An
            # echo that still lists tokens a later edit removed is not that subset.
            if (
                not edited[_DISPLAY_OPTIONS_CONTROL]
                and "display-options" in _callback_trigger_ids()
                and scene_id in backend.scene_store.scenes
            ):
                state = backend.get_state(scene_id)
                live_visible = visible_display_options(
                    state.get("display_mode"), state.get("display_options")
                )
                submitted = received[_DISPLAY_OPTIONS_CONTROL]
                submitted_tokens = {option for option in (submitted or []) if option}
                live_tokens = {option for option in live_visible if option}
                if submitted_tokens < live_tokens:
                    edited[_DISPLAY_OPTIONS_CONTROL] = True
            if not any(edited):
                # The inner callback still records the browser interaction epoch.
                return capture(scene_id, *args, _browser_controls=(), **kwargs)
            state = backend.get_state(scene_id)
            if not _acknowledged_versions_cover(stamp, state):
                live = _scene_control_values(
                    state, visible_range=backend.resolved_atom_property_range(state)
                )
                effective = [
                    value if changed else live[index]
                    for index, value, changed in zip(_POLL_CLIENT_CONTROL_INDEX, received, edited)
                ]
                args = (*effective, *args[count:])
            return capture(scene_id, *args, _capture_base=state, _browser_controls=received, **kwargs)

        return submit

    return decorate


# Sidebar values Dash appends before the interaction fence. A direct test
# call stops at the sidebar; the browser also sends the epoch and client id.
_POLL_FENCE_EXTRA = 2

# Per browser, not per process. Two pages can sit on different scenes;
# one page's tab switch must not silence the other's poll.
_fence_lock = threading.Lock()
_browser_scenes: dict[str, str] = {}
_browser_epochs: dict[str, int] = {}
_browser_seen: dict[str, float] = {}
# A browser that has been gone this long no longer owns its epoch. The
# next page that reuses the id starts clean. One client's expiry does not
# clear the others.
_FENCE_CLIENT_TTL_SECONDS = 1800.0


def _touch_fence_client_locked(client_id: str | None) -> None:
    now = time.monotonic()
    if client_id:
        _browser_seen[str(client_id)] = now
    expired = [
        key
        for key, seen in _browser_seen.items()
        if now - seen > _FENCE_CLIENT_TTL_SECONDS
    ]
    for key in expired:
        _browser_seen.pop(key, None)
        _browser_scenes.pop(key, None)
        _browser_epochs.pop(key, None)


def split_poll_fence(client_controls):
    """Split ``(sidebar..., epoch, client_id)`` from a historical sidebar tuple.

    The fence is present only when every sidebar state was sent and the two
    trailing states follow it. Shorter direct calls keep the previous contract.
    """
    controls = tuple(client_controls or ())
    if len(controls) != len(_POLL_CLIENT_CONTROL_INDEX) + _POLL_FENCE_EXTRA:
        return controls, None, None, False
    *sidebar, epoch, client_id = controls
    return tuple(sidebar), epoch, client_id, True


def note_interaction_epoch(client_id, epoch) -> None:
    """Remember the newest interaction generation for one browser."""
    if not client_id or epoch is None:
        return
    try:
        observed = int(epoch)
    except (TypeError, ValueError):
        return
    with _fence_lock:
        _touch_fence_client_locked(None)
        key = str(client_id)
        _browser_seen[key] = time.monotonic()
        if observed > _browser_epochs.get(key, 0):
            _browser_epochs[key] = observed


def claim_browser_scene(client_id, scene_id, filled: dict, epoch=None) -> None:
    """Record the scene a browser just selected and point capture at it.

    The scene note and the filled-scene guard move together. A poll that
    still names the previous scene cannot publish between those two writes.
    """
    delivered = str(scene_id or "")
    with _fence_lock:
        _touch_fence_client_locked(str(client_id) if client_id else None)
        if client_id and delivered:
            _browser_scenes[str(client_id)] = delivered
        if epoch is not None and client_id:
            try:
                observed = int(epoch)
            except (TypeError, ValueError):
                observed = None
            if (
                observed is not None
                and observed > _browser_epochs.get(str(client_id), 0)
            ):
                _browser_epochs[str(client_id)] = observed
        _remember_filled_scene_locked(filled, client_id, delivered)


def _remember_filled_scene_locked(filled: dict, client_id, scene_id) -> None:
    """Point the capture guard at ``scene_id`` while ``_fence_lock`` is held."""
    delivered = str(scene_id or "")
    filled["id"] = delivered
    if not client_id:
        return
    clients = filled.get("by_client")
    if not isinstance(clients, dict):
        clients = {}
        filled["by_client"] = clients
    clients[str(client_id)] = delivered
    # A browser whose fence entry expired leaves this guard too.
    for key in [key for key in clients if key not in _browser_seen]:
        clients.pop(key, None)


def remember_filled_scene(filled: dict, client_id, scene_id) -> None:
    """Record the scene whose controls were just published for one browser.

    ``filled["id"]`` stays the last writer so an unfenced caller keeps the
    historical guard. ``filled["by_client"]`` is the per-browser guard and
    expires with that browser's fence entry.
    """
    with _fence_lock:
        _touch_fence_client_locked(str(client_id) if client_id else None)
        _remember_filled_scene_locked(filled, client_id, scene_id)



def _drop_acknowledged_pending(backend, state, *, exact=False) -> None:
    """Drop a queued snapshot the tab or poll callback is already delivering.

    Duplicate arms ``pending_state`` and then selects the new tab. This
    callback writes that scene's controls, including the rename box. Leaving
    the snapshot queued makes the next poll write the same label again and
    replace text the user has started typing. A snapshot that moved past the
    state being delivered (a rename that landed mid-switch) stays queued.
    Only this scene's queue entry is dropped.
    """
    with backend._lock:
        scene_id = str(state.get("scene_id") or "")
        mapping = getattr(backend, "_pending_by_scene", None) or {}
        pending = mapping.get(scene_id) if isinstance(mapping, dict) else None
        if not isinstance(pending, dict):
            slot = backend.pending_state
            if isinstance(slot, dict) and str(slot.get("scene_id") or "") == scene_id:
                pending = slot
        if not isinstance(pending, dict):
            return
        # get_state adds transport metadata absent from queued snapshots.
        if exact and any(key not in state or state[key] != value for key, value in pending.items()):
            return
        if str(pending.get("scene_id") or "") != scene_id:
            return
        if any(
            int(pending.get(key, 0) or 0) > int(state.get(key, 0) or 0)
            for key in _STATE_VERSION_KEYS
        ):
            return
        if isinstance(mapping, dict):
            mapping.pop(scene_id, None)
        slot = backend.pending_state
        if isinstance(slot, dict) and str(slot.get("scene_id") or "") == scene_id:
            backend._pending_slot = None


def _restore_pending_if_absent(backend, state) -> None:
    """Put a snapshot back when a stale poll had already taken it.

    A tab switch or a newer edit can land after the poll passed its first
    check and popped the queue. A snapshot that arrived in that window
    stays; only an empty queue is filled.
    """
    if not isinstance(state, dict):
        return
    with backend._lock:
        scene_id = str(state.get("scene_id") or "")
        mapping = getattr(backend, "_pending_by_scene", None) or {}
        if scene_id and isinstance(mapping, dict) and isinstance(mapping.get(scene_id), dict):
            return
        slot = backend.pending_state
        if isinstance(slot, dict) and str(slot.get("scene_id") or "") == scene_id:
            return
        if slot is None:
            backend.pending_state = state
        else:
            from .pending_queue import remember_pending

            remember_pending(backend, state, replace_slot=False)


def acknowledged_display_options(stamp, patch=None):
    """Checklist a capture started from, or None when the stamp has none.

    When ``patch`` is writing the checklist, record that stamp and the
    sidebar ``display_version`` it was issued at. A later stored list is
    kept only when that display version is newer than this one.
    """
    parsed = _parse_controls_stamp(stamp)
    controls = parsed.get("controls") if isinstance(parsed, dict) else None
    acknowledged = None
    if isinstance(controls, list) and len(controls) > 1 and isinstance(controls[1], list):
        acknowledged = list(controls[1])
    if (
        isinstance(patch, dict)
        and "display_options" in patch
        and acknowledged is not None
    ):
        patch["_display_option_ack"] = acknowledged
        if isinstance(parsed, dict) and "display_version" in parsed:
            patch["_display_option_ack_version"] = parsed.get("display_version")
    return acknowledged


def held_checklist(checklist_out, stamp, state, submitted):
    """Paint the stored checklist when the sidebar stamp is older than the scene.

    The capture otherwise echoes the list the browser submitted. That
    list is the pre-edit checklist when a newer token was stored while
    the request was in flight. Order is the stamp's ``display_version``.
    """
    if not isinstance(state, dict):
        return checklist_out
    parsed = _parse_controls_stamp(stamp) or {}
    if "display_version" not in parsed:
        return checklist_out
    try:
        started = int(parsed.get("display_version") or 0)
        live = int(state.get("display_version", 0) or 0)
    except (TypeError, ValueError):
        return checklist_out
    if live <= started:
        return checklist_out
    visible = visible_display_options(state.get("display_mode"), state.get("display_options"))
    if list(visible) == list(submitted or []):
        return checklist_out
    return visible


def checklist_after_reconcile(mode, reconciled, incoming):
    """Checklist value after display options are reconciled.

    Returns ``no_update`` when the control already shows that value, so
    restoring a stored Cell boundary does not echo another ``capture_state``.
    """
    visible = visible_display_options(mode, reconciled)
    if list(visible) == list(incoming or []):
        return no_update
    return visible


def interaction_fence_children():
    """Hidden stores for one browser's poll fence.

    The epoch and client id travel with sidebar captures. The sink is the
    acknowledgement output; it is not shown.
    """
    return (
        dcc.Store(id="ui-interaction-epoch", data=0),
        dcc.Store(id="ui-client-id", data=None),
        dcc.Store(id="view-projection-ticket", data=None),
        html.Div(id="ui-interaction-sink", style={"display": "none"}),
    )


def filled_scene_id(filled: dict, client_id=None) -> str:
    """Scene id the next sidebar capture may write for this browser."""
    with _fence_lock:
        if client_id:
            clients = filled.get("by_client")
            if isinstance(clients, dict):
                recorded = clients.get(str(client_id))
                if recorded:
                    return str(recorded)
        return str(filled.get("id") or "")


def poll_request_is_stale(client_id, scene_id, epoch, *, supplied: bool) -> bool:
    """Read-only check used before a poll consumes a queued snapshot."""
    if not supplied or not client_id:
        return False
    with _fence_lock:
        return _poll_is_stale_locked(str(client_id), scene_id, epoch)


def claim_poll_publish(
    client_id, scene_id, epoch, filled: dict, *, supplied: bool
) -> bool:
    """Publish a poll only for the scene and generation that sent it.

    Unfenced callers (direct tests and the first paint) keep the historical
    write. A fenced poll whose browser has since switched scenes or edited
    returns without moving the filled-scene guard.
    """
    delivered = str(scene_id or "")
    with _fence_lock:
        _touch_fence_client_locked(str(client_id) if client_id else None)
        if supplied and client_id:
            key = str(client_id)
            if _poll_is_stale_locked(key, scene_id, epoch):
                return False
            try:
                _browser_epochs[key] = int(0 if epoch is None else epoch)
            except (TypeError, ValueError):
                return False
        _remember_filled_scene_locked(filled, client_id, delivered)
        return True


def _poll_is_stale_locked(client_id: str, scene_id, epoch) -> bool:
    recorded_scene = _browser_scenes.get(client_id)
    if recorded_scene is not None and recorded_scene != str(scene_id or ""):
        return True
    try:
        observed = int(0 if epoch is None else epoch)
    except (TypeError, ValueError):
        return True
    return observed < _browser_epochs.get(client_id, 0)


def _preserve_inflight_controls(outputs, client_controls, stamp, state) -> None:
    parsed = _parse_controls_stamp(stamp) or {}
    acknowledged = parsed.get("controls")
    covered = _acknowledged_versions_cover(stamp, state)
    for offset, (index, client) in enumerate(zip(_POLL_CLIENT_CONTROL_INDEX, client_controls)):
        if index >= len(outputs):
            break
        unchanged = covered or (
            isinstance(acknowledged, list)
            and offset < len(acknowledged)
            and _control_values_match(acknowledged[offset], outputs[index])
        )
        if unchanged and not _control_values_match(client, outputs[index]):
            outputs[index] = no_update
        elif (
            offset == _DISPLAY_OPTIONS_CONTROL
            and isinstance(acknowledged, list)
            and offset < len(acknowledged)
            and not _control_values_match(client, acknowledged[offset])
        ):
            # The server and the browser both changed the checklist. Keep the
            # boxes the user clicked; Dash may not have sent that capture yet.
            seen, shown = set(acknowledged[offset] or []), list(client or [])
            removed = seen - set(shown)
            merged = [item for item in outputs[index] or [] if item not in removed]
            merged += [item for item in shown if item not in seen and item not in merged]
            outputs[index] = no_update if merged == shown else merged


def omit_unchanged_switch_controls(outputs, client_controls):
    """Avoid cascading updates for values the switching browser already has."""
    # A tab switch already supplies the complete state and stamp.
    # Echoing identical widget values also triggers their Dash
    # descendants, including expensive display/edit callbacks.
    for index, value in zip(_POLL_CLIENT_CONTROL_INDEX, client_controls):
        if index not in _SWITCH_ALWAYS_SENT_SELECTIONS and value == outputs[index]:
            outputs[index] = no_update
