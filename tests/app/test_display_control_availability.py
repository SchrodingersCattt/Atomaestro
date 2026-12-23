from types import SimpleNamespace

import pytest
from dash import no_update

from mat_viewer.app import ViewerBackend, callbacks_state
from mat_viewer.app.display_controls import (
    display_option_hint,
    display_option_items,
    reconcile_display_options,
    retain_newer_display_options,
    visible_display_options,
)


def test_cell_boundary_is_disabled_outside_its_render_scope():
    options = {item["value"]: item for item in display_option_items("cluster", ["axes"])}
    assert options["unit_cell_box"]["disabled"]
    assert options["wrap_into_cell"]["disabled"]
    assert "cluster" in display_option_hint("cluster")
    assert all(
        not item.get("disabled", False)
        for key, item in options.items()
        if key not in {"unit_cell_box", "wrap_into_cell"}
    )


@pytest.mark.parametrize("mode", ["formula_unit", "asymmetric_unit"])
def test_cell_boundary_can_be_forced_on_a_partial_cell_scope(mode):
    """The box is off there by default, so the checkbox must be able to turn it on."""
    options = {item["value"]: item for item in display_option_items(mode, [])}
    assert not options["unit_cell_box"]["disabled"]
    assert options["wrap_into_cell"]["disabled"]
    assert "wrap" in display_option_hint(mode).lower()
    assert visible_display_options(mode, ["unit_cell_box", "wrap_into_cell"]) == ["unit_cell_box"]


def test_cell_boundary_is_available_in_unit_cell_scope():
    options = {item["value"]: item for item in display_option_items("unit_cell", [])}
    assert not options["unit_cell_box"]["disabled"]
    assert not options["wrap_into_cell"]["disabled"]
    assert display_option_hint("unit_cell") == ""


def test_wrap_into_cell_is_available_in_unit_cell_scope():
    options = {item["value"]: item for item in display_option_items("unit_cell", [])}
    assert not options["wrap_into_cell"]["disabled"]
    assert options["wrap_into_cell"]["label"] == "Wrap into cell"


def test_previously_selected_scope_options_are_hidden_until_unit_cell():
    """A checked Cell boundary or wrap stays stored, and is unchecked while disabled.

    Unchecking happens in Unit cell. Outside that scope the controls are
    disabled, so the checklist does not leave them looking checked.
    """
    selected = ["unit_cell_box", "wrap_into_cell"]
    options = {item["value"]: item for item in display_option_items("cluster", selected)}
    assert options["unit_cell_box"]["disabled"]
    assert options["wrap_into_cell"]["disabled"]
    assert visible_display_options("cluster", selected) == []
    assert reconcile_display_options("cluster", [], "unit_cell", selected) == selected


def test_disabled_cell_boundary_is_not_shown_checked():
    selected = ["labels", "unit_cell_box", "wrap_into_cell"]
    options = {item["value"]: item for item in display_option_items("cluster", selected)}
    assert options["unit_cell_box"]["disabled"]
    assert options["wrap_into_cell"]["disabled"]
    assert visible_display_options("cluster", selected) == ["labels"]
    assert reconcile_display_options("cluster", ["labels"], "unit_cell", selected) == selected


def test_returning_to_unit_cell_restores_a_hidden_boundary_preference():
    restored = reconcile_display_options(
        "unit_cell",
        ["labels"],
        "cluster",
        ["labels", "unit_cell_box", "wrap_into_cell"],
    )
    assert restored == ["labels", "unit_cell_box", "wrap_into_cell"]
    assert visible_display_options("unit_cell", restored) == restored


def test_explicit_cell_boundary_outside_unit_cell_is_stored():
    stored = reconcile_display_options(
        "cluster",
        ["labels", "unit_cell_box", "wrap_into_cell"],
        "cluster",
        ["labels"],
    )
    assert stored == ["labels", "unit_cell_box", "wrap_into_cell"]
    assert visible_display_options("cluster", stored) == ["labels"]


def test_late_checklist_keeps_a_cell_boundary_checked_while_it_ran():
    """A slow axes write must not drop a cell boundary stored after it started."""
    assert retain_newer_display_options(
        ["hydrogens", "unit_cell_box"],
        ["hydrogens"],
        ["axes", "hydrogens"],
    ) == ["hydrogens", "unit_cell_box"]
    assert retain_newer_display_options(
        ["hydrogens", "unit_cell_box"],
        ["hydrogens"],
        ["hydrogens", "unit_cell_box"],
    ) == ["hydrogens"]


def test_checklist_matching_the_stamp_keeps_the_users_uncheck():
    """A list equal to the stamp is the user's current checklist.

    C: Cell boundary was stored, the stamp never listed it, and the user
    submitted the stamp list. The boundary stays off.
    D: Axes was stored, the stamp listed only hydrogens, and the user
    submitted that list. Axes stays off.
    """
    assert retain_newer_display_options(
        ["axes", "unit_cell_box"],
        ["axes"],
        ["axes"],
    ) == ["axes"]
    assert retain_newer_display_options(
        ["axes", "hydrogens"],
        ["hydrogens"],
        ["hydrogens"],
    ) == ["hydrogens"]
    # A stamp that still lists tokens a later edit removed is not an uncheck.
    assert retain_newer_display_options(
        ["unit_cell_box"],
        ["axes", "hydrogens", "unit_cell_box"],
        ["axes", "hydrogens", "unit_cell_box"],
    ) == ["unit_cell_box"]
    # The same lists with a current revision are still that uncheck.
    assert retain_newer_display_options(
        ["axes", "unit_cell_box"],
        ["axes"],
        ["axes"],
        acknowledged_revision=4,
        live_revision=4,
    ) == ["axes"]
    assert retain_newer_display_options(
        ["axes", "hydrogens"],
        ["hydrogens"],
        ["hydrogens"],
        acknowledged_revision=4,
        live_revision=4,
    ) == ["hydrogens"]


def test_stale_stamp_keeps_a_boundary_stored_after_it_was_issued():
    """E: proposed matches the stamp, but the store changed after that stamp.

    The trigger cannot tell this from the user's uncheck. The sidebar
    stamp's display version can: the stamp is older than the stored
    scene, so the cell boundary written afterwards stays.
    """
    assert retain_newer_display_options(
        ["hydrogens", "unit_cell_box"],
        ["hydrogens"],
        ["hydrogens"],
        acknowledged_revision=1,
        live_revision=2,
    ) == ["hydrogens", "unit_cell_box"]


def test_committed_checklist_keeps_a_newer_cell_boundary(tmp_path):
    backend = ViewerBackend(
        preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path)
    )
    try:
        scene_id = backend.active_scene_id()
        backend.patch_state(
            {"display_options": ["axes", "hydrogens"]},
            scene_id=scene_id,
            broadcast=False,
        )
        backend.patch_state(
            {
                "display_options": ["hydrogens", "unit_cell_box"],
                "_display_option_ack": ["axes", "hydrogens"],
            },
            scene_id=scene_id,
            broadcast=False,
        )
        stored = backend.get_state(scene_id)["display_options"]
        assert "unit_cell_box" in stored
        backend.patch_state(
            {
                "display_options": ["hydrogens"],
                "_display_option_ack": ["axes", "hydrogens"],
            },
            scene_id=scene_id,
            broadcast=False,
        )
        stored = backend.get_state(scene_id)["display_options"]
        assert stored == ["hydrogens", "unit_cell_box"]
        backend.patch_state(
            {
                "display_options": ["hydrogens"],
                "_display_option_ack": ["hydrogens", "unit_cell_box"],
            },
            scene_id=scene_id,
            broadcast=False,
        )
        assert "unit_cell_box" not in backend.get_state(scene_id)["display_options"]
    finally:
        backend.close(wait=False)


def test_unchecking_cell_boundary_in_unit_cell_clears_it():
    cleared = reconcile_display_options(
        "unit_cell",
        ["labels"],
        "unit_cell",
        ["labels", "unit_cell_box", "wrap_into_cell"],
    )
    assert "unit_cell_box" not in cleared
    assert "wrap_into_cell" not in cleared


class _CallbackRegistry:
    def __init__(self):
        self.callbacks = {}

    def callback(self, *args, **kwargs):
        def register(fn):
            self.callbacks[fn.__name__] = fn
            return fn

        return register


def test_cell_boundary_checkbox_returns_when_scope_returns(tmp_path, monkeypatch):
    """Unit cell (box on) → Cluster (unchecked, preference kept) → Unit cell (checked)."""
    backend = ViewerBackend(
        preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path)
    )
    try:
        backend.patch_state(
            {
                "display_mode": "unit_cell",
                "display_options": ["labels", "unit_cell_box", "wrap_into_cell"],
            },
            broadcast=False,
        )
        registry = _CallbackRegistry()
        callbacks_state.register_state_callbacks(registry, backend)

        def capture(mode, options):
            monkeypatch.setattr(
                callbacks_state,
                "callback_context",
                SimpleNamespace(triggered=[{"prop_id": "display-mode-selector.value"}]),
            )
            state = backend.get_state()
            return registry.callbacks["capture_state"](
                state["scene_id"],
                mode,
                options,
                state["atom_scale"],
                state["bond_radius"],
                state["minor_opacity"],
                state["material"],
                state["style"],
                state["disorder"],
                state["ortep_mode"],
                state["axis_scale"],
                state["topology_site_index"],
                ["enabled"] if state.get("topology_enabled") else [],
                [],
                "auto",
                None,
                "viridis",
                "auto",
                None,
                None,
                None,
                "#BDBDBD",
                [],
            )

        items, _hint, visible = registry.callbacks["update_display_availability"](
            "cluster", ["labels", "unit_cell_box", "wrap_into_cell"]
        )
        by_value = {item["value"]: item for item in items}
        assert by_value["unit_cell_box"]["disabled"]
        assert by_value["wrap_into_cell"]["disabled"]
        assert visible == ["labels"]
        _stored, checklist, _stamp = capture("cluster", visible)
        stored = backend.get_state()
        assert stored["display_mode"] == "cluster"
        assert "unit_cell_box" in stored["display_options"]
        assert "wrap_into_cell" in stored["display_options"]
        assert checklist is no_update

        _items, _hint, still_hidden = registry.callbacks["update_display_availability"](
            "unit_cell", ["labels"]
        )
        assert still_hidden is no_update
        _stored, checklist, _stamp = capture("unit_cell", ["labels"])
        stored = backend.get_state()
        assert stored["display_mode"] == "unit_cell"
        assert "unit_cell_box" in stored["display_options"]
        assert "wrap_into_cell" in stored["display_options"]
        assert checklist == ["labels", "unit_cell_box", "wrap_into_cell"]
    finally:
        backend.close()


def _sidebar_call(state, checklist):
    """Poll inputs plus a stamp whose checklist is ``checklist``."""
    from mat_viewer.app.scene_controls import (
        _POLL_CLIENT_CONTROL_INDEX,
        _scene_control_values,
        _scene_controls_stamp,
    )

    values = list(_scene_control_values(state))
    values[2] = list(checklist)
    stamp = _scene_controls_stamp(state, values)
    controls = [values[index] for index in _POLL_CLIENT_CONTROL_INDEX]
    return controls, stamp


def _capture_checklist(backend, registry, monkeypatch, controls, stamp, trigger):
    monkeypatch.setattr(
        callbacks_state,
        "callback_context",
        SimpleNamespace(triggered=[{"prop_id": f"{trigger}.value"}]),
    )
    state = backend.get_state()
    registry.callbacks["capture_state"](state["scene_id"], *controls, stamp)
    return backend.get_state()["display_options"]


def test_capture_honors_an_uncheck_the_stamp_never_listed(tmp_path, monkeypatch):
    """C and D through capture_state: the user's list matches the stamp.

    The stamp is the visible checklist and can lag a token already stored.
    Submitting that stamp from the checklist control is the user's uncheck.
    """
    backend = ViewerBackend(
        preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path)
    )
    try:
        registry = _CallbackRegistry()
        callbacks_state.register_state_callbacks(registry, backend)
        scene_id = backend.active_scene_id()
        backend.patch_state(
            {"display_mode": "unit_cell", "display_options": ["axes", "unit_cell_box"]},
            scene_id=scene_id,
            broadcast=False,
        )
        controls, stamp = _sidebar_call(backend.get_state(scene_id), ["axes"])
        stored = _capture_checklist(
            backend, registry, monkeypatch, controls, stamp, "display-options"
        )
        assert stored == ["axes"]

        backend.patch_state(
            {"display_mode": "formula_unit", "display_options": ["axes", "hydrogens"]},
            scene_id=scene_id,
            broadcast=False,
        )
        controls, stamp = _sidebar_call(backend.get_state(scene_id), ["hydrogens"])
        stored = _capture_checklist(
            backend, registry, monkeypatch, controls, stamp, "display-options"
        )
        assert stored == ["hydrogens"]
    finally:
        backend.close(wait=False)


def test_capture_keeps_a_boundary_stored_after_the_checklist_started(tmp_path, monkeypatch):
    """The stale Axes write still cannot drop a boundary stored after it started."""
    backend = ViewerBackend(
        preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path)
    )
    try:
        registry = _CallbackRegistry()
        callbacks_state.register_state_callbacks(registry, backend)
        scene_id = backend.active_scene_id()
        backend.patch_state(
            {"display_mode": "unit_cell", "display_options": ["axes", "hydrogens"]},
            scene_id=scene_id,
            broadcast=False,
        )
        controls, stamp = _sidebar_call(backend.get_state(scene_id), ["axes", "hydrogens"])
        controls[1] = ["hydrogens"]
        backend.patch_state(
            {"display_options": ["hydrogens", "unit_cell_box"]},
            scene_id=scene_id,
            broadcast=False,
        )
        stored = _capture_checklist(
            backend, registry, monkeypatch, controls, stamp, "display-options"
        )
        assert stored == ["hydrogens", "unit_cell_box"]
    finally:
        backend.close(wait=False)


def test_capture_keeps_a_boundary_written_after_the_stamp(tmp_path, monkeypatch):
    """E through capture: the browser still shows the pre-edit checklist.

    The stamp and the submitted list are both hydrogens. The cell boundary
    was stored after that stamp. The write must not drop it, and the
    response must paint the stored checklist rather than the stale echo.
    """
    backend = ViewerBackend(
        preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path)
    )
    try:
        registry = _CallbackRegistry()
        callbacks_state.register_state_callbacks(registry, backend)
        scene_id = backend.active_scene_id()
        backend.patch_state(
            {"display_mode": "unit_cell", "display_options": ["hydrogens"]},
            scene_id=scene_id,
            broadcast=False,
        )
        backend.patch_state({"show_unit_cell": False}, scene_id=scene_id, broadcast=False)
        controls, stamp = _sidebar_call(backend.get_state(scene_id), ["hydrogens"])
        issued = backend.get_state(scene_id)["display_version"]
        backend.patch_state(
            {"display_options": ["hydrogens", "unit_cell_box"]},
            scene_id=scene_id,
            broadcast=False,
        )
        assert backend.get_state(scene_id)["display_version"] > issued
        monkeypatch.setattr(
            callbacks_state,
            "callback_context",
            SimpleNamespace(triggered=[{"prop_id": "display-options.value"}]),
        )
        _state, checklist, _stamp = registry.callbacks["capture_state"](
            scene_id, *controls, stamp
        )
        stored = backend.get_state(scene_id)["display_options"]
        assert stored == ["hydrogens", "unit_cell_box"]
        assert checklist == ["hydrogens", "unit_cell_box"]
    finally:
        backend.close(wait=False)


def test_mode_return_restores_a_boundary_the_stamp_hid(tmp_path, monkeypatch):
    """Leaving the checklist untouched while changing scope is not an uncheck."""
    backend = ViewerBackend(
        preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path)
    )
    try:
        registry = _CallbackRegistry()
        callbacks_state.register_state_callbacks(registry, backend)
        scene_id = backend.active_scene_id()
        backend.patch_state(
            {
                "display_mode": "cluster",
                "display_options": ["axes", "unit_cell_box"],
            },
            scene_id=scene_id,
            broadcast=False,
        )
        controls, stamp = _sidebar_call(backend.get_state(scene_id), ["axes"])
        controls[0] = "unit_cell"
        stored = _capture_checklist(
            backend, registry, monkeypatch, controls, stamp, "display-mode-selector"
        )
        assert "unit_cell_box" in stored
        assert backend.get_state(scene_id)["display_mode"] == "unit_cell"
    finally:
        backend.close(wait=False)
