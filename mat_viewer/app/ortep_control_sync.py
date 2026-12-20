"""Sidebar ORTEP displacement-size controls.

``fixed_hydrogen_radius`` draws H/D at a display radius, not a measured ADP.
It is also what an unset mode resolves to. An empty field uses the 0.15 Å
display default. The other modes clear a
stored radius so it cannot be applied on the next figure.
"""

from __future__ import annotations

import math

from dash import Input, Output

from ..render.ortep_policy import normalize_adp_selection
from .scene_controls import DEFAULT_FIXED_HYDROGEN_RADIUS

_ORTEP_SIZE_TRIGGERS = frozenset({"ortep-adp-selector", "ortep-radius-input"})

# Runs in the browser: a tab switch refills the mode selector and must not
# spend a server request on this gate (issue 411).
FIXED_RADIUS_GATE_JS = "function(mode) { return mode !== 'fixed_hydrogen_radius'; }"


def register_ortep_radius_callback(app) -> None:
    """Enable the radius field only while fixed H/D size is selected."""
    if not hasattr(app, "clientside_callback"):
        return
    app.clientside_callback(
        FIXED_RADIUS_GATE_JS,
        Output("ortep-radius-input", "disabled"),
        Input("ortep-adp-selector", "value"),
    )


def ortep_controls_alone(triggered_props) -> bool:
    """True when this Dash batch came only from the size controls.

    Those controls are also filled by scene sync. That fill must not run
    the sidebar capture, which would write the checklist and the camera
    fit back over a click that is still in flight.
    """
    names = set(triggered_props or ())
    return bool(names) and names <= _ORTEP_SIZE_TRIGGERS


def ortep_only_patch(triggered_props, previous, mode, radius):
    """Size fields when this batch only touched those controls.

    ``None`` means another control fired. ``{}`` is a scene-sync fill:
    the saved policy already matches, so the checklist must stay put.
    """
    if not ortep_controls_alone(triggered_props):
        return None
    return ortep_size_patch(triggered_props, previous, mode, radius)


def ortep_size_patch(triggered_props, previous, mode, radius) -> dict:
    """Mode and radius to store when the user edited the size controls.

    Hydrating the sidebar exposes the inferred mode of an older scene.
    That exposure matches the saved policy and returns an empty patch, so
    it does not rebuild the figure.
    """
    if not _ORTEP_SIZE_TRIGGERS.intersection(triggered_props or ()):
        return {}
    resolved = display_hydrogen_radius(mode, radius)
    # Compare drawn policies: an unset saved mode and fixed H/D at the
    # default radius are the same figure and need no patch.
    saved = normalize_adp_selection(
        previous.get("ortep_adp_mode"), previous.get("ortep_hydrogen_radius"), warn=False
    )
    if (mode, resolved) == saved:
        return {}
    return {"ortep_adp_mode": mode, "ortep_hydrogen_radius": resolved}


def display_hydrogen_radius(mode, radius):
    """Radius stored for the selected mode.

    Fixed mode without a number uses 0.15 Å. A non-numeric or non-positive
    value is a validation error. Every other mode stores no radius.
    """
    if mode != "fixed_hydrogen_radius":
        return None
    if radius in (None, ""):
        return DEFAULT_FIXED_HYDROGEN_RADIUS
    try:
        value = float(radius)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "Hydrogen display radius must be a positive number of angstroms."
        ) from exc
    if not math.isfinite(value) or value <= 0:
        raise ValueError(
            "Hydrogen display radius must be a positive number of angstroms."
        )
    return value
