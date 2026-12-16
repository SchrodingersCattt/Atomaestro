"""Sidebar editor rows for the selected tab, refreshed by one request.

Atom groups, bond groups, polyhedra and display transforms each keep their
own edit callback. A tab switch used to send one request per editor to
rebuild its rows (issue 411). This callback rebuilds all four lists from a
single state read; the edit callbacks read the tab as ``State``.
"""
from __future__ import annotations

from dash import Input, Output, callback_context, no_update

from .editor_tables import (
    _atom_groups_table_rows,
    _bond_groups_table_rows,
    _polyhedra_table_rows,
)
from .editor_transforms import _transforms_table_rows
from .status_helpers import surface_callback_error

ROW_CONTAINERS = (
    "atom-groups-rows-container",
    "bond-groups-rows-container",
    "polyhedra-rows-container",
    "transforms-rows-container",
)


def scene_editor_rows(backend, scene_id) -> tuple:
    """Rows of the four editors for ``scene_id``, in ``ROW_CONTAINERS`` order.

    A closed tab returns ``no_update`` everywhere. One editor that cannot
    be built reports its error and keeps its rows; the others still move to
    the selected scene.
    """
    scene_id = scene_id or backend.active_scene_id()
    if not scene_id or scene_id not in backend.scene_store.scenes:
        return (no_update,) * len(ROW_CONTAINERS)
    state = backend.get_state(scene_id)
    elements = backend.element_options(state)
    builders = (
        ("Atom groups", lambda: _atom_groups_table_rows(
            backend.list_atom_groups(scene_id=scene_id), elements)),
        ("Bond groups", lambda: _bond_groups_table_rows(
            backend.list_bond_groups(scene_id=scene_id), elements)),
        ("Polyhedra", lambda: _polyhedra_table_rows(
            backend.list_polyhedron_specs(scene_id=scene_id),
            backend.species_options(state.get("structure")))),
        ("Transforms", lambda: _transforms_table_rows(
            backend.list_transforms(scene_id=scene_id), scene_id=scene_id)),
    )
    rows = []
    for label, build in builders:
        try:
            rows.append(build())
        except Exception as exc:  # noqa: BLE001 - shown in the status banner
            surface_callback_error(label, exc, callback_ctx=callback_context)
            rows.append(no_update)
    return tuple(rows)


def register_scene_editor_rows(app, backend) -> None:
    """Register the single tab-switch writer of the editor row lists."""

    @app.callback(
        *[Output(container, "children", allow_duplicate=True) for container in ROW_CONTAINERS],
        Input("scene-tabs", "value"),
        prevent_initial_call=True,
    )
    def refresh_scene_editor_rows(scene_id):
        return scene_editor_rows(backend, scene_id)


__all__ = ["ROW_CONTAINERS", "register_scene_editor_rows", "scene_editor_rows"]
