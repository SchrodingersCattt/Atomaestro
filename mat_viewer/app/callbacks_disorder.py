from __future__ import annotations

from dash import Input, Output, State, no_update

from ..phone.candidates import HARD_MAX_CANDIDATES
from .disorder_presenter import _coerce_count, _coerce_seed, _replica_rows


# Pure-browser preview path:
#
# 1. When ``disorder-replicas-store`` changes after Resolve, inject one
#    transparent Mesh3d trace per replica. This is the only point where preview
#    geometry is added to Plotly.
# 2. Hover only flips opacity on those already-existing traces. It never edits
#    ``x/y/z/i/j/k`` geometry or ``visible``. In Plotly gl3d, both geometry
#    edits and ``visible=false -> true`` can re-enter scene setup and snap the
#    camera before any restore can run.
_PREPARE_PREVIEW_JS = """
function(store) {
    if (window.MatterVisDisorderPreview) return window.MatterVisDisorderPreview.prepare(store);
    return window.dash_clientside.no_update;
}
"""

_HOVER_PREVIEW_JS = """
function(replicaId, store) {
    if (window.MatterVisDisorderPreview) return window.MatterVisDisorderPreview.hover(replicaId, store);
    return window.dash_clientside.no_update;
}
"""


def register_disorder_callbacks(app, backend):
    from .callbacks_candidates import register_candidate_callbacks

    register_candidate_callbacks(app, backend)

    app.clientside_callback(
        _PREPARE_PREVIEW_JS,
        Output("disorder-preview-sink", "data", allow_duplicate=True),
        Input("disorder-replicas-store", "data"),
        prevent_initial_call=True,
    )

    app.clientside_callback(
        _HOVER_PREVIEW_JS,
        Output("disorder-preview-sink", "data", allow_duplicate=True),
        Input("disorder-hover-id", "data"),
        State("disorder-replicas-store", "data"),
        prevent_initial_call=True,
    )

    @app.callback(
        Output("disorder-persist-sink", "data"),
        Input("disorder-resolve-method", "value"),
        Input("disorder-resolve-count", "value"),
        Input("disorder-resolve-seed", "value"),
        State("scene-tabs", "value"),
        State("disorder-replicas-store", "data"),
        prevent_initial_call=True,
    )
    def persist_resolve_inputs(method, count, seed, scene_id, store):
        # Persists the resolve inputs to backend state for reload/REST, but
        # outputs to a dummy sink (NOT ``agent-state-store``) so changing
        # the mode / count / seed never rebuilds the Plotly figure.
        scene_id = scene_id or backend.active_scene_id()
        if scene_id and scene_id not in backend.scene_store.scenes:
            return no_update
        # The replica store is stamped with the scene whose rows are on
        # screen. A tab change can update ``scene-tabs`` before the method
        # widgets; do not persist that stale method onto the new scene.
        if (
            isinstance(store, dict)
            and store.get("scene_id")
            and str(store.get("scene_id")) != str(scene_id)
        ):
            return no_update
        method = str(method or "enumerate")
        count = _coerce_count(count)
        seed = _coerce_seed(seed)
        current = backend.get_state(scene_id).get("disorder_resolve") or {}
        next_value = {"method": method, "count": count, "seed": seed}
        if current == next_value:
            return no_update
        backend.commit_patch({"disorder_resolve": next_value}, scene_id=scene_id, broadcast=False)
        return no_update

    @app.callback(
        Output("disorder-replicas-store", "data", allow_duplicate=True),
        Output("disorder-replicas-list", "children", allow_duplicate=True),
        Output("disorder-resolve-method", "value", allow_duplicate=True),
        Output("disorder-resolve-count", "value", allow_duplicate=True),
        Output("disorder-resolve-seed", "value", allow_duplicate=True),
        Input("scene-tabs", "value"),
        State("disorder-replicas-store", "data"),
        State("disorder-resolve-method", "value"),
        State("disorder-resolve-count", "value"),
        State("disorder-resolve-seed", "value"),
        prevent_initial_call=True,
    )
    def clear_disorder_rows_on_scene_change(
        scene_id, store, shown_method=None, shown_count=None, shown_seed=None
    ):
        """Show the selected scene's resolve results, not the previous tab's.

        The list widget is global. Switching tabs used to blank it and
        leave the method/count/seed inputs on the scene that was left.
        An input that already shows the scene's value is left alone, so
        ``persist_resolve_inputs`` does not echo it back (issue 411).
        """
        if not scene_id or scene_id not in backend.scene_store.scenes:
            return (no_update,) * 5
        state = backend.get_state(scene_id)
        resolve = state.get("disorder_resolve") or {}
        replicas = list(state.get("disorder_replicas") or [])
        if isinstance(store, dict) and str(store.get("scene_id") or "") == str(scene_id):
            # Same scene: keep browser-only preview meshes already on the rows.
            return (no_update,) * 5
        status = "ok" if replicas else "idle"
        method = str(resolve.get("method") or "enumerate")
        count = min(HARD_MAX_CANDIDATES, _coerce_count(resolve.get("count")))
        seed = resolve.get("seed")
        return (
            {
                "scene_id": scene_id,
                "status": status,
                "method": method,
                "count": count,
                "seed": seed,
                "replicas": replicas,
            },
            _replica_rows(replicas, status=status),
            no_update if method == shown_method else method,
            no_update if count == shown_count else count,
            no_update if seed == shown_seed else seed,
        )


__all__ = [name for name in globals() if not name.startswith("__")]
