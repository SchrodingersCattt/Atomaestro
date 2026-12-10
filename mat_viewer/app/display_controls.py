"""Describe view controls without changing scientific or display state."""

_HIDDEN_DISPLAY_TOKENS = frozenset({"monochrome"})
_SCOPE_LIMITED_OPTIONS = ("unit_cell_box", "wrap_into_cell")


def display_option_items(mode, selected=()):
    """Checklist options for the Display pane.

    Cell boundary and wrap into cell are interactive only in Unit cell scope.
    Outside that scope both options are disabled. Callers must also pass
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
            "disabled": mode != "unit_cell",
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
    return "Cell boundary and wrap into cell are available in Unit cell scope."


def visible_display_options(mode, selected):
    """Checklist value for ``mode``.

    The stored option list can keep ``unit_cell_box`` and ``wrap_into_cell``
    while another scope is active so returning to Unit cell restores the
    choice. The checkbox itself must be unchecked whenever it is disabled.
    """
    visible = [
        opt
        for opt in (selected or [])
        if opt and opt not in _HIDDEN_DISPLAY_TOKENS
    ]
    if mode != "unit_cell":
        hidden = set(_SCOPE_LIMITED_OPTIONS)
        visible = [opt for opt in visible if opt not in hidden]
    return visible


def reconcile_display_options(mode, incoming, previous_mode, previous_options):
    """Persist display options without letting a disabled checkbox drop a preference.

    Outside Unit cell, Cell boundary and wrap into cell are disabled and shown
    unchecked. A checklist echo that simply omits either token must not forget
    a choice the user turned on. Switching back into Unit cell reveals those
    stored choices. Unchecking while Unit cell is active clears that token.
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
        if mode != "unit_cell":
            # An explicit token (API, or the checklist before the scope change
            # strips it) is a real preference. A value that merely omits the
            # token is the disabled checkbox reporting itself unchecked.
            if token in incoming or not stored:
                continue
            result.append(token)
            continue
        if previous_mode != "unit_cell" and stored and token not in incoming:
            result.append(token)
    return result


def _revision_predates(acknowledged_revision, live_revision) -> bool:
    """True when the stamp was issued before the stored checklist changed."""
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
    that stamp's checklist revision is still current: the visible list
    can omit a token the store already held. The same list is a stale
    echo when the stored checklist changed after the stamp was issued,
    and tokens stored since then stay. A matching list that still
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
