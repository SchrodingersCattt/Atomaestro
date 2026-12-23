"""Describe view controls and the display defaults that follow the scope."""

from ..structure.inspect import default_show_unit_cell

_HIDDEN_DISPLAY_TOKENS = frozenset({"monochrome"})
_SCOPE_LIMITED_OPTIONS = ("unit_cell_box", "wrap_into_cell")


def _scope_disabled(mode) -> set[str]:
    """Scope-limited options that ``mode`` cannot show."""
    if mode == "unit_cell":
        return set()
    if mode == "cluster":
        return set(_SCOPE_LIMITED_OPTIONS)
    return {"wrap_into_cell"}


def request_cell_box_choice(payload: dict) -> dict:
    """A REST write naming a mode and a full checklist also names the box."""
    options = payload.get("display_options")
    if "show_unit_cell" in payload or options is None:
        return payload
    if payload.get("display_mode") in (None, "cluster"):
        return payload
    return {**payload, "show_unit_cell": "unit_cell_box" in options}


def apply_cell_box_default(state, patch, previous_options, scene) -> None:
    """Keep the Cell boundary choice and its checkbox token in step.

    ``state["show_unit_cell"]`` is None until the user (or a caller) chooses:
    an explicit value in ``patch``, or a checklist edit that turns the box on
    or off. While it is None the token follows the display mode's default.
    """
    token = "unit_cell_box"
    options = list(state.get("display_options") or [])
    if "show_unit_cell" in patch:
        choice = patch["show_unit_cell"]
    elif patch.get("display_options") is not None and (token in options) != (token in previous_options):
        choice = token in options
    else:
        choice = state.get("show_unit_cell")
    if choice is None:
        visible = default_show_unit_cell(scene, str(state.get("display_mode") or "formula_unit"))
    else:
        choice = visible = bool(choice)
    state["show_unit_cell"] = choice
    if visible and token not in options:
        options.append(token)
    elif not visible and state.get("display_mode") != "cluster":
        # A cluster never draws the token (``style_for_state``), so keep it.
        options = [option for option in options if option != token]
    state["display_options"] = options


def display_option_items(mode, selected=()):
    """Checklist options for the Display pane.

    Wrap into cell is interactive only in Unit cell scope, and Cell boundary
    in every scope but Cluster. Callers must also pass
    :func:`visible_display_options` as the checklist value so a disabled row
    is not left looking checked. ``selected`` is retained for callers that
    still pass the current value.
    """
    del selected
    return [
        {"label": "Labels", "value": "labels"},
        {"label": "Axes", "value": "axes"},
        {"label": "Disorder only", "value": "minor_only"},
        {"label": "Hydrogens", "value": "hydrogens"},
        {
            "label": "Cell boundary",
            "value": "unit_cell_box",
            "disabled": "unit_cell_box" in _scope_disabled(mode),
        },
        {
            "label": "Wrap into cell",
            "value": "wrap_into_cell",
            "disabled": mode != "unit_cell",
        },
    ]


def display_option_hint(mode):
    if mode == "unit_cell":
        return ""
    if mode == "cluster":
        return "A cluster has no cell: Cell boundary and wrap into cell are unavailable."
    return "Wrap into cell is available in Unit cell scope."


def visible_display_options(mode, selected):
    """Checklist value for ``mode``.

    The stored option list can keep ``unit_cell_box`` and ``wrap_into_cell``
    while a scope that disables them is active so leaving it restores the
    choice. The checkbox itself must be unchecked whenever it is disabled.
    """
    visible = [
        opt
        for opt in (selected or [])
        if opt and opt not in _HIDDEN_DISPLAY_TOKENS
    ]
    hidden = _scope_disabled(mode)
    return [opt for opt in visible if opt not in hidden]


def reconcile_display_options(mode, incoming, previous_mode, previous_options):
    """Persist display options without letting a disabled checkbox drop a preference.

    A scope that disables an option shows it unchecked. A checklist echo that
    simply omits the token must not forget a choice the user turned on.
    Switching to a scope that enables it reveals the stored choice, and
    unchecking it there clears the token.
    """
    incoming = [
        opt
        for opt in (incoming or [])
        if opt and opt not in _HIDDEN_DISPLAY_TOKENS
    ]
    previous = [
        opt
        for opt in (previous_options or [])
        if opt and opt not in _HIDDEN_DISPLAY_TOKENS
    ]
    result = list(incoming)
    for token in _SCOPE_LIMITED_OPTIONS:
        stored = token in previous
        if token in _scope_disabled(mode):
            # An explicit token (API, or the checklist before the scope change
            # strips it) is a real preference. A value that merely omits the
            # token is the disabled checkbox reporting itself unchecked.
            if token in incoming or not stored:
                continue
            result.append(token)
            continue
        if token in _scope_disabled(previous_mode) and stored and token not in incoming:
            result.append(token)
    return result


def _revision_predates(acknowledged_revision, live_revision) -> bool:
    """True when the sidebar stamp's display version predates the scene."""
    if acknowledged_revision is None or live_revision is None:
        return False
    try:
        return int(acknowledged_revision) < int(live_revision)
    except (TypeError, ValueError):
        return False


def retain_newer_display_options(
    live,
    proposed,
    acknowledged,
    *,
    acknowledged_revision=None,
    live_revision=None,
):
    """Apply one checklist edit without dropping a token stored after it started.

    ``acknowledged`` is the checklist that edit started from. Tokens it
    turns on or off are applied to ``live``. A cell boundary checked by
    a later edit stays when this edit had not seen it yet.

    A submitted list that matches the stamp is the user's uncheck when
    that stamp's display version is still current: the visible list
    can omit a token the store already held. The same list is a stale
    echo when the scene's display version moved after the stamp was
    issued, and tokens stored since then stay. A matching list that still
    contains tokens a later edit removed is left alone.
    """
    proposed_options = [option for option in (proposed or []) if option]
    acknowledged_options = {option for option in (acknowledged or []) if option}
    proposed_set = set(proposed_options)
    if proposed_set == acknowledged_options:
        live_options = [option for option in (live or []) if option]
        if proposed_set <= set(live_options):
            if not _revision_predates(acknowledged_revision, live_revision):
                return list(proposed_options)
            retained = list(proposed_options)
            for option in live_options:
                if option not in proposed_set and option not in retained:
                    retained.append(option)
            return retained
        return live_options
    removed = acknowledged_options - proposed_set
    retained = list(proposed_options)
    for option in live or []:
        if (
            option
            and option not in proposed_set
            and option not in removed
            and option not in retained
        ):
            retained.append(option)
    return retained


def state_draws_strict_cell(state) -> bool:
    """Whether ``state`` builds a strict cell (``wrap_into_cell`` in Unit cell).

    ``ViewerBackend.scene_for_state`` passes ``include_boundary_replicas=not
    state_draws_strict_cell(state)``; the periodic fade default reads the
    same answer.
    """
    options = state.get("display_options") or ()
    if isinstance(options, (str, bytes)):
        options = ()
    return state.get("display_mode", "formula_unit") == "unit_cell" and (
        "wrap_into_cell" in set(options)
    )


def resolved_periodic_fade(state) -> bool:
    """Whether the outward periodic fade is drawn for ``state``.

    ``state["fade_periodic_bonds"]`` is ``True``/``False`` when chosen
    explicitly and ``None`` (or absent) when unset. Unset follows the scene
    default of ``render.periodic_fade.resolve_periodic_fade``: on, except
    off for a strict cell.
    """
    from ..render.periodic_fade import resolve_periodic_fade

    proxy = {"unit_cell_boundary_replicas": not state_draws_strict_cell(state)}
    return resolve_periodic_fade(state.get("fade_periodic_bonds"), proxy).enabled


def periodic_fade_notice(backend, state):
    """Strict-cell default notice for ``state``, or ``None``.

    Only an unset ``fade_periodic_bonds`` on a strict cell can produce it,
    and only when that scene would draw at least one visible stub.
    """
    from ..render.periodic_fade import resolve_periodic_fade

    if state.get("fade_periodic_bonds") is not None or not state_draws_strict_cell(state):
        return None
    scene = backend.scene_for_state(state)
    style = {"show_hydrogen": backend.show_hydrogen_for_state(state)}
    return resolve_periodic_fade(None, scene, with_notice=True, style=style).notice


def surface_periodic_fade_notice(backend, state, patch) -> None:
    """Show the strict-cell fade notice on the status banner after an edit.

    Runs only for edits that can change the default (scope, display options,
    the fade switch), the same banner other render warnings use.
    """
    if not patch.keys() & {"display_mode", "display_options", "fade_periodic_bonds"}:
        return
    notice = periodic_fade_notice(backend, state)
    if notice:
        from .status_helpers import emit_legacy_status

        emit_legacy_status(f"Warning: {notice}")


def captured_fade_value(triggered_props, checklist, previous):
    """Fade switch to store from a sidebar capture.

    The checkbox shows the resolved value, so only a click on the checkbox
    itself stores an explicit value; any other edit keeps the stored one
    (possibly unset).
    """
    if "fade-periodic-bonds" in triggered_props:
        return "on" in (checklist or [])
    return previous.get("fade_periodic_bonds")
