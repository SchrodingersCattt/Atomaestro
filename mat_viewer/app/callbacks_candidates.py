"""Dash controls for immutable disorder generations and revision downloads."""

from __future__ import annotations

import json
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from dash import Input, Output, State, callback_context, dcc, html, no_update

from ..structure.disorder_status import candidate_resolution
from ..style.disorder import atom_is_disordered
from .disorder_presenter import (
    _coerce_count,
    _coerce_seed,
    _preview_mesh_for_indices,
    _replica_rows,
)
from .candidate_comparison import candidate_pair
from .session_limits import CLIENT_TABLE_LIMIT, remember_bounded


def _slot_key(scene_id, client_id):
    """One comparison slot per browser page and scene."""
    return (str(client_id or ""), str(scene_id or ""))


def _slot(backend, scene_id, client_id):
    return (getattr(backend, "_comparison_slots", None) or {}).get(_slot_key(scene_id, client_id))


def begin_candidate_comparison(backend, scene_id, key, *, seen_generation=None, client_id=None):
    """Start or reuse one page's comparison generation for a scene.

    Returns ``(generation, existing_job_id, superseded_job_id, stale)``.
    A newer key takes the next generation. The superseded job is returned
    so the caller can release it after this lock, not while a worker holds
    it. ``key is None`` clears the slot. A callback that still carries an
    older ``seen_generation`` does not replace or clear the newer slot.

    Slots are keyed by ``(client_id, scene_id)``, so another page on the same
    scene neither clears nor supersedes this page's preview. Generations come
    from one backend counter and never restart, so a cleared slot cannot hand
    an old generation number to a new comparison.
    """
    with backend._lock:
        slots = getattr(backend, "_comparison_slots", None)
        if slots is None:
            slots = backend._comparison_slots = {}
        slot_key = _slot_key(scene_id, client_id)
        slot = slots.get(slot_key)
        if (
            isinstance(slot, dict)
            and seen_generation is not None
            and int(slot["generation"]) > int(seen_generation)
            and slot.get("key") != key
        ):
            return slot["generation"], slot.get("job_id"), None, True
        if key is None:
            old_job = slot.get("job_id") if isinstance(slot, dict) else None
            slots.pop(slot_key, None)
            return None, None, old_job, False
        if isinstance(slot, dict) and slot.get("key") == key:
            # Same comparison, including a begin that has not noted its job
            # yet. Bumping generation here makes the in-flight note fail and
            # lets an overlapping poll start a second draw.
            return slot["generation"], slot.get("job_id"), None, False
        generation = int(getattr(backend, "_comparison_generation", 0) or 0) + 1
        backend._comparison_generation = generation
        old_job = slot.get("job_id") if isinstance(slot, dict) else None
        remember_bounded(
            slots,
            slot_key,
            {"generation": generation, "key": key, "job_id": None},
            CLIENT_TABLE_LIMIT,
        )
        return generation, None, old_job, False


def note_candidate_comparison(backend, scene_id, generation, job_id, *, client_id=None) -> bool:
    """Bind ``job_id`` only if ``generation`` is still this page's current one.

    A generation that already names a different job keeps that job. Two
    callbacks can both observe an empty slot before either note lands, and
    the later note must not replace the draw the first one published.
    """
    with backend._lock:
        slot = _slot(backend, scene_id, client_id)
        if not isinstance(slot, dict) or slot.get("generation") != generation:
            return False
        current = slot.get("job_id")
        if current and current != job_id:
            return False
        slot["job_id"] = job_id
        return True


def candidate_comparison_current(backend, scene_id, generation, *, client_id=None) -> bool:
    with backend._lock:
        slot = _slot(backend, scene_id, client_id)
        return isinstance(slot, dict) and slot.get("generation") == generation


def _release_comparison_job(jobs, job_id) -> None:
    if not job_id:
        return
    try:
        jobs.release(job_id)
    except Exception:
        return


def _checked_set(backend, scene_id, job):
    if not job or job["scene_id"] != scene_id:
        raise ValueError("Select the scene used to generate these candidates.")
    try:
        record = backend.disorder_candidate_job(job["job_id"])
    except KeyError as exc:
        raise ValueError("This candidate set has expired. Run Resolve again.") from exc
    if record["status"] != "ready":
        raise ValueError(
            record.get("error")
            or "This candidate set is unavailable. Run Resolve again."
        )
    result = record["result"]
    if backend.scientific_scene_ref(scene_id).to_dict() != result["input"]:
        raise ValueError("The displayed revision has changed. Run Resolve again.")
    return result


def _hover_rows(backend, scene_id, result, cancelled):
    """Project the retained source sites into outline traces on a worker."""
    state = backend.get_state(scene_id)
    scene = backend.scene_for_state(state)
    style = backend.style_for_state(state, scene=scene)
    # Only the source model supplies disorder membership. A display replica
    # of a confirmed site can map to the same outline index more than once.
    drawn = {
        atom["_mck_atom_id"]: atom["_source_index"]
        for atom in scene.get("draw_atoms", [])
        if atom.get("_mck_atom_id")
        and "_source_index" in atom
        and atom_is_disordered(atom)
    }
    replicas = []
    for row in result["candidates"]:
        if cancelled():
            return {}
        indices = {drawn[site] for site in row["kept_site_ids"] if site in drawn}
        replicas.append(
            {
                "id": row["candidate_id"],
                "candidate_id": row["candidate_id"],
                "realization_id": row["realization_id"],
                "label": row["label"],
                "n_sites": row["n_sites"],
                "duplicate_of": row["duplicate_of"],
                "preview_mesh": _preview_mesh_for_indices(scene, style, indices)
                if indices
                else {},
            }
        )
    return {"replicas": replicas}


def _options(result):
    return [
        {"label": row["label"], "value": row["candidate_id"]}
        for row in result["candidates"]
    ]


def _empty_result_status(result) -> str:
    """Keep a recorded empty-set status. Do not relabel candidates as ordered."""

    return candidate_resolution(result)


def _rows_state(scene_id, status, rows=()):
    return {
        "scene_id": scene_id,
        "status": status,
        "replicas": list(rows),
    }, _replica_rows(rows, status=status)


def _cancel_set(backend, job):
    if job.get("rows_job"):
        backend.scientific_jobs().release(job["rows_job"])
    try:
        backend.cancel_disorder_candidates(job["job_id"])
    except KeyError:
        # The bounded generation store may already have discarded this handle.
        pass


def _warnings(result):
    return " ".join(
        str(item.get("message", item) if isinstance(item, dict) else item)
        for item in result.get("warnings", ())
    )


def _comparison_figures(panels):
    tiles = [
        html.Figure(
            [
                html.Img(src=panel["src"], alt=f"{panel['label']}, unit-cell view"),
                html.Figcaption(panel["label"]),
            ],
            **{
                "data-camera": json.dumps(panel["camera"]),
                "data-fingerprint": panel["fingerprint"],
            },
        )
        for panel in panels
    ]
    return html.Div(
        [
            html.Div(tiles, className="disorder-comparison-pair"),
            html.Button(
                "Enlarge comparison",
                type="button",
                className="operation-button disorder-enlarge",
            ),
        ]
    )


def candidate_controls(job, scene_id, reference):
    """Reference choices and tool visibility for the selected tab's job.

    Reference implementation of ``CANDIDATE_CONTROLS_JS``, which runs in
    the browser so a tab switch spends no request on it (issue 411).
    """
    current = job if job and job["scene_id"] == scene_id else {}
    options = [
        {"label": "Source revision", "value": "source"},
        *current.get("options", []),
    ]
    value = reference if any(row["value"] == reference for row in options) else "source"
    return (
        options,
        no_update if value == reference else value,
        current.get("phase") != "ready",
        current.get("phase") not in {"generating", "outlines", "ready"},
    )


CANDIDATE_CONTROLS_JS = """
function(job, sceneId, reference) {
  var current = (job && job.scene_id === sceneId) ? job : {};
  var options = [{label: 'Source revision', value: 'source'}].concat(current.options || []);
  var known = options.some(function (row) { return row.value === reference; });
  var value = known ? reference : 'source';
  var phase = current.phase;
  return [
    options,
    value === reference ? window.dash_clientside.no_update : value,
    phase !== 'ready',
    ['generating', 'outlines', 'ready'].indexOf(phase) < 0
  ];
}
"""


def register_candidate_callbacks(app, backend):
    @app.callback(
        Output("disorder-job", "data"),
        Output("disorder-job-poll", "disabled"),
        Output("disorder-replicas-store", "data", allow_duplicate=True),
        Output("disorder-replicas-list", "children", allow_duplicate=True),
        Output("disorder-action-status", "children"),
        Output("operate-scene-focus", "data", allow_duplicate=True),
        Input("disorder-resolve-btn", "n_clicks"),
        Input("disorder-cancel", "n_clicks"),
        Input("disorder-commit", "n_clicks"),
        Input("disorder-job-poll", "n_intervals"),
        Input("scene-tabs", "value"),
        State("disorder-resolve-method", "value"),
        State("disorder-resolve-count", "value"),
        State("disorder-resolve-seed", "value"),
        State("disorder-job", "data"),
        State("disorder-selected-id", "data"),
        prevent_initial_call=True,
    )
    def manage_candidates(
        _resolve, _cancel, _commit, _tick, scene_id, method, count, seed, job, selected
    ):
        trigger = callback_context.triggered_id
        if not scene_id:
            return (no_update,) * 6
        try:
            if trigger == "scene-tabs":
                if job and job["scene_id"] == scene_id:
                    polling = job["phase"] in {"generating", "outlines"}
                    return no_update, not polling, no_update, no_update, no_update, no_update
                if job and job.get("output_scene_id") == scene_id:
                    return no_update, True, no_update, no_update, no_update, no_update
                saved = backend.get_state(scene_id).get("disorder_replicas") or []
                if saved and saved[0].get("job_id"):
                    restored = {
                        "scene_id": scene_id,
                        "job_id": saved[0]["job_id"],
                        "phase": "ready",
                    }
                    result = _checked_set(backend, scene_id, restored)
                    return (
                        {**restored, "options": _options(result)},
                        True,
                        no_update,
                        no_update,
                        "",
                        no_update,
                    )
                return no_update, True, no_update, no_update, "", no_update
            if trigger == "disorder-resolve-btn":
                ref = backend.scientific_scene_ref(scene_id)
                started = backend.start_disorder_candidates(
                    scene_id,
                    structure_id=ref.id,
                    expected_revision=ref.revision,
                    method=method or "enumerate",
                    count=_coerce_count(count),
                    seed=_coerce_seed(seed),
                )
                if (
                    job
                    and job["scene_id"] == scene_id
                    and job["phase"] in {"generating", "outlines", "ready"}
                ):
                    _cancel_set(backend, job)
                new_job = {
                    "job_id": started["job_id"],
                    "scene_id": scene_id,
                    "phase": "generating",
                }
                return (
                    new_job,
                    False,
                    *_rows_state(scene_id, "running"),
                    "Generating candidates…",
                    no_update,
                )
            if not job or job["scene_id"] != scene_id:
                return (no_update,) * 6
            if trigger == "disorder-cancel":
                _cancel_set(backend, job)
                backend.commit_patch(
                    {"disorder_replicas": []}, scene_id=scene_id, broadcast=False
                )
                return (
                    None,
                    True,
                    *_rows_state(scene_id, "cancelled"),
                    "Candidates cancelled.",
                    no_update,
                )
            if trigger == "disorder-commit":
                result = _checked_set(backend, scene_id, job)
                row = next(
                    (r for r in result["candidates"] if r["candidate_id"] == selected),
                    None,
                )
                if row is None:
                    raise ValueError("Select a candidate from this generation.")
                commit = backend.commit_operation(
                    selected,
                    scene_id=scene_id,
                    expected_revision=result["input"]["revision"],
                    request_id=f"disorder:{job['job_id']}:{selected}",
                )
                output = commit["output"]
                target = commit["scene_id"]
                focus = {
                    "operation": "commit_disorder_candidate",
                    "source_scene_id": scene_id,
                    "result_scene_id": target,
                    "revision": output["revision"],
                    "generation": backend.scene_generation(target),
                }
                status = f"Committed {row['label']} as revision {output['revision']}."
                return (
                    {**job, "phase": "committed", "output_scene_id": target},
                    True,
                    no_update,
                    no_update,
                    status,
                    focus,
                )
            if job["phase"] == "generating":
                record = backend.disorder_candidate_job(job["job_id"])
                if record["status"] in {"running", "queued", "pending"}:
                    return (no_update,) * 6
                result = _checked_set(backend, scene_id, job)
                if not result["candidates"]:
                    resolution = _empty_result_status(result)
                    return (
                        None,
                        True,
                        *_rows_state(scene_id, resolution),
                        _warnings(result),
                        no_update,
                    )
                draw = backend.scientific_jobs().submit(
                    lambda cancelled: _hover_rows(backend, scene_id, result, cancelled),
                    pool="display",
                )
                next_job = {
                    **job,
                    "phase": "outlines",
                    "rows_job": draw["job_id"],
                    "options": _options(result),
                }
                return (
                    next_job,
                    False,
                    no_update,
                    no_update,
                    "Preparing candidates…",
                    no_update,
                )
            if job["phase"] == "outlines":
                draw = backend.scientific_jobs().status(job["rows_job"])
                if draw["status"] in {"running", "queued", "pending"}:
                    return (no_update,) * 6
                if draw["status"] != "ready":
                    raise ValueError(
                        draw.get("error") or "Candidate previews were cancelled."
                    )
                result = _checked_set(backend, scene_id, job)
                rows = draw["result"]["replicas"]
                saved = [
                    {k: v for k, v in row.items() if k != "preview_mesh"}
                    | {"job_id": job["job_id"]}
                    for row in rows
                ]
                if backend.get_state(scene_id).get("disorder_replicas") != saved:
                    backend.commit_patch(
                        {"disorder_replicas": saved}, scene_id=scene_id, broadcast=False
                    )
                # An interval response can already be in flight when this page
                # disables the timer. Keep its immutable result readable until
                # the page cancels or replaces this generation.
                ready = {**job, "phase": "ready"}
                noun = "candidate" if len(rows) == 1 else "candidates"
                message = f"{len(rows)} {noun} from revision {result['input']['revision']}."
                if result["method"] == "random":
                    message += f" Seed {result['seed']}."
                message = (message + " " + _warnings(result)).strip()
                return (
                    ready,
                    True,
                    *_rows_state(scene_id, "ok", rows),
                    message,
                    no_update,
                )
            return (no_update,) * 6
        except Exception as exc:
            if trigger in {"disorder-commit", "disorder-resolve-btn"}:
                return no_update, no_update, no_update, no_update, str(exc), no_update
            if trigger == "scene-tabs":
                return None, True, no_update, no_update, str(exc), no_update
            return None, True, *_rows_state(scene_id, "failed"), str(exc), no_update

    app.clientside_callback(
        CANDIDATE_CONTROLS_JS,
        Output("disorder-reference", "options"),
        Output("disorder-reference", "value"),
        Output("disorder-candidate-tools", "hidden"),
        Output("disorder-cancel", "disabled"),
        Input("disorder-job", "data"),
        Input("scene-tabs", "value"),
        State("disorder-reference", "value"),
    )

    @app.callback(
        Output("disorder-comparison-job", "data"),
        Output("disorder-comparison-poll", "disabled"),
        Output("disorder-comparison", "children"),
        Output("disorder-commit", "disabled"),
        Input("disorder-job", "data"),
        Input("disorder-selected-id", "data"),
        Input("disorder-reference", "value"),
        Input("scene-tabs", "value"),
        Input("disorder-comparison-poll", "n_intervals"),
        State("disorder-comparison-job", "data"),
        State("ui-client-id", "data"),
        prevent_initial_call=True,
    )
    def compare(job, selected, reference, scene_id, _tick, ticket, client_id=None):
        jobs = backend.scientific_jobs()
        generation = None
        try:
            active = job and job["scene_id"] == scene_id and job["phase"] == "ready"
            choice = bool(
                active and any(row["value"] == selected for row in job["options"])
            )
            key = [job["job_id"], reference, selected] if choice else None
            seen_generation = (
                ticket.get("generation") if isinstance(ticket, dict) else None
            )
            if not choice:
                _generation, _existing, old_job, stale = begin_candidate_comparison(
                    backend, scene_id, None, seen_generation=seen_generation, client_id=client_id
                )
                if stale:
                    return (no_update,) * 4
                _release_comparison_job(jobs, old_job)
                return None, True, "", True
            generation, existing, old_job, stale = begin_candidate_comparison(
                backend, scene_id, key, seen_generation=seen_generation, client_id=client_id
            )
            if stale:
                return (no_update,) * 4
            _release_comparison_job(jobs, old_job)
            if ticket and ticket.get("job_id") not in {existing, None}:
                # A Dash store can still name a job this generation replaced.
                if ticket.get("job_id") != existing:
                    _release_comparison_job(jobs, ticket.get("job_id"))
            if not existing:
                result = _checked_set(backend, scene_id, job)
                draw = jobs.submit(
                    lambda cancelled: candidate_pair(
                        backend.effect_session(), result, reference, selected, cancelled
                    ),
                    pool="display",
                )
                if not note_candidate_comparison(
                    backend, scene_id, generation, draw["job_id"], client_id=client_id
                ):
                    _release_comparison_job(jobs, draw["job_id"])
                    return (no_update,) * 4
                return (
                    {"job_id": draw["job_id"], "key": key, "generation": generation},
                    False,
                    "Rendering comparison…",
                    True,
                )
            if not candidate_comparison_current(backend, scene_id, generation, client_id=client_id):
                return (no_update,) * 4
            draw = jobs.status(existing)
            if draw["status"] in {"running", "queued", "pending"}:
                return (no_update,) * 4
            if draw["status"] != "ready":
                raise ValueError(draw.get("error") or "Comparison cancelled.")
            # The last comparison remains available to concurrent polls until a
            # different choice (or cancelling the group) releases this ticket.
            return no_update, True, _comparison_figures(draw["result"]["panels"]), False
        except Exception as exc:
            if generation is not None and not candidate_comparison_current(
                backend, scene_id, generation, client_id=client_id
            ):
                return (no_update,) * 4
            return None, True, str(exc), True

    @app.callback(
        Output("revision-download", "data"),
        Output("revision-export-status", "children"),
        Input("revision-export", "n_clicks"),
        State("scene-tabs", "value"),
        prevent_initial_call=True,
    )
    def download_revision(_clicks, scene_id):
        try:
            ref = backend.scientific_scene_ref(scene_id)
            export = backend.export_scientific_revision(
                ref.id, ref.revision, frame_ref=ref.frame_ref
            )
            buf = BytesIO()
            with ZipFile(buf, "w", compression=ZIP_DEFLATED) as archive:
                archive.writestr("structure.cif", export["cif"].encode("utf-8"))
                archive.writestr(
                    "provenance.json",
                    json.dumps(export["provenance"], ensure_ascii=False, indent=2),
                )
            return dcc.send_bytes(buf.getvalue(), f"revision-{ref.revision}.zip"), ""
        except Exception as exc:
            return no_update, str(exc)
