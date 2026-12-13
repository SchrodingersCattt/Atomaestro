"""Shared disorder row and preview presentation for the Dash panels.

The candidate panel and the resolve panel both render these rows. Neither
callback module imports the other.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from dash import html

from ..render.selection import disorder_preview_outline_trace


def _coerce_count(value: Any) -> int:
    try:
        return max(1, min(int(value), 128))
    except (TypeError, ValueError):
        return 5


def _coerce_seed(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _preview_mesh_for_indices(scene: dict[str, Any], style: dict[str, Any], raw_indices: Iterable[int]) -> dict[str, list]:
    """Pre-compute the outline mesh once (at resolve time) so the hover
    path can be a pure-browser ``Plotly.restyle`` with zero server round
    trip. Matched by ``_source_index`` (not label) so symmetry copies that
    share a scene label don't collapse distinct replicas onto one set."""
    source_indices = {int(idx) for idx in raw_indices}
    trace_json = disorder_preview_outline_trace(
        scene, style, highlight_source_indices=source_indices
    ).to_plotly_json()

    def _coerce(arr: Any) -> list:
        if arr is None:
            return []
        return [float(v) if isinstance(v, float) else v for v in list(arr)]

    return {key: _coerce(trace_json.get(key)) for key in ("x", "y", "z", "i", "j", "k")}


def _replica_rows(replicas: list[dict[str, Any]], *, status: str = "ok") -> list[Any]:
    if status in {"error", "failure"}:
        return [html.Div(
            "Disorder resolution failed. The structure was not treated as ordered.",
            className="disorder-empty disorder-empty--error",
        )]
    if status == "idle":
        return [html.Div("Run Resolve to list ordered disorder replicas.", className="disorder-empty")]
    if status in {"running", "cancelled", "failed"}:
        return []
    if status == "degraded" and not replicas:
        return [html.Div(
            "Disorder is present, but the solver returned no ordered candidates.",
            className="disorder-empty disorder-empty--error",
        )]
    if status == "candidates" and not replicas:
        return [html.Div(
            "Disorder candidates were recorded, but no rows were returned.",
            className="disorder-empty disorder-empty--error",
        )]
    if not replicas:
        return [html.Div("No SHELX-style disorder replicas found.", className="disorder-empty")]

    rows: list[Any] = []
    for replica in replicas:
        replica_id = str(replica.get("candidate_id") or replica.get("id") or "")
        kept = replica.get("n_sites", replica.get("kept_count", 0))
        rows.append(
            html.Button(
                [
                    html.Div(
                        str(replica.get("label") or replica_id or "Replica"),
                        className="disorder-row-title",
                    ),
                    html.Div(
                        f"{kept} sites" + (" · repeated realization" if replica.get("duplicate_of") else ""),
                        className="disorder-row-meta",
                    ),
                ],
                id={"type": "disorder-row", "replica_id": replica_id},
                className="disorder-row",
                type="button",
                **{"data-replica-id": replica_id, "data-realization": replica.get("realization_id", ""), "aria-pressed": "false"},
            )
        )
    return rows
