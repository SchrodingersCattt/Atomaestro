from __future__ import annotations

from typing import Any

from dash import dcc, html

from ..phone.candidates import HARD_MAX_CANDIDATES


def _operation_count(value: Any) -> int:
    try:
        return max(1, min(int(value), HARD_MAX_CANDIDATES))
    except (TypeError, ValueError):
        return 5


def _operation_panel_section(disorder_resolve: dict[str, Any] | None = None):
    disorder_resolve = disorder_resolve or {}
    return html.Section(
        [
            html.Div("Structural operations", className="analysis-section-title"),
            html.Div(
                "Use Commit to create a structure revision. "
                "Display repeats are in the Display tab.",
                className="operation-help-text",
            ),
            html.Div(
                [
                    html.Div("Build supercell", className="operation-subsection-title"),
                    html.Div(
                        [
                            dcc.Input(id="operate-supercell-a", type="number", min=1, step=1, value=2, debounce=True, className="operation-number-input"),
                            dcc.Input(id="operate-supercell-b", type="number", min=1, step=1, value=2, debounce=True, className="operation-number-input"),
                            dcc.Input(id="operate-supercell-c", type="number", min=1, step=1, value=1, debounce=True, className="operation-number-input"),
                            html.Button("Commit supercell", id="operate-supercell-btn", n_clicks=0, className="operation-button"),
                        ],
                        className="operation-control-row",
                    ),
                    html.Div(id="operate-status", className="operation-help-text"),
                    dcc.Store(id="operate-scene-focus"),
                    dcc.Store(id="operate-commit-applied"),
                ],
                className="operation-subsection",
            ),
            html.Div(
                [
                    html.Div("Resolve disorder", className="operation-subsection-title"),
                    html.Label("Mode", htmlFor="disorder-resolve-method", className="analysis-label"),
                    dcc.Dropdown(
                        id="disorder-resolve-method",
                        options=[
                            {"label": "Optimal (1)", "value": "optimal"},
                            {"label": "Enumerate (top-N)", "value": "enumerate"},
                            {"label": "Random sample", "value": "random"},
                        ],
                        value=str(disorder_resolve.get("method") or "enumerate"),
                        clearable=False,
                        className="analysis-control",
                    ),
                    html.Div(
                        [
                            html.Label(
                                "Count",
                                htmlFor="disorder-resolve-count",
                                className="analysis-label operation-inline-label",
                            ),
                            dcc.Input(
                                id="disorder-resolve-count",
                                type="number",
                                min=1,
                                max=HARD_MAX_CANDIDATES,
                                step=1,
                                value=_operation_count(disorder_resolve.get("count")),
                                debounce=True,
                                className="operation-number-input",
                            ),
                            html.Label(
                                "Seed",
                                htmlFor="disorder-resolve-seed",
                                className="analysis-label operation-inline-label",
                            ),
                            dcc.Input(
                                id="disorder-resolve-seed",
                                type="number",
                                step=1,
                                value=disorder_resolve.get("seed"),
                                placeholder="random",
                                debounce=True,
                                className="operation-number-input",
                            ),
                        ],
                        className="operation-control-row",
                    ),
                    html.Div([
                        html.Button("Resolve", id="disorder-resolve-btn", n_clicks=0, className="operation-button"),
                        html.Button("Cancel candidates", id="disorder-cancel", disabled=True, className="operation-button"),
                    ], className="operation-control-row"),
                    dcc.Store(id="disorder-job"),
                    dcc.Store(id="disorder-selected-id"),
                    dcc.Store(id="disorder-comparison-job"),
                    dcc.Interval(id="disorder-job-poll", interval=500, disabled=True),
                    dcc.Interval(id="disorder-comparison-poll", interval=500, disabled=True),
                    html.Div(id="disorder-action-status", className="operation-help-text", role="status"),
                    dcc.Loading(
                        id="disorder-replicas-loading",
                        type="dot",
                        color="#2f6df6",
                        children=html.Div(
                            id="disorder-replicas-list",
                            className="disorder-replicas-list",
                            children=[
                                html.Div(
                                    "Run Resolve to list ordered disorder replicas.",
                                    className="disorder-empty",
                                )
                            ],
                        ),
                    ),
                    html.Div([
                        html.Label("Compare selected candidate with", htmlFor="disorder-reference", className="analysis-label"),
                        dcc.Dropdown(id="disorder-reference", value="source", clearable=False,
                                     options=[{"value": "source", "label": "Source revision"}]),
                        html.Div(id="disorder-comparison", **{"aria-live": "polite"}),
                        html.Button("Commit selected candidate", id="disorder-commit",
                                    disabled=True, className="operation-button"),
                    ], id="disorder-candidate-tools", hidden=True),
                ],
                className="operation-subsection",
            ),
            html.Div(
                [
                    html.Div("Current structure", className="operation-subsection-title"),
                    html.Div(
                        "Download the loaded source structure as a CIF file. "
                        "Display scope and view transforms do not change the source.",
                        className="operation-help-text",
                    ),
                    html.Button(
                        "Export CIF",
                        id="export-cif-btn",
                        n_clicks=0,
                        className="operation-button",
                        title="Download the current source structure as a CIF file",
                    ),
                    html.Button("Export CIF and provenance", id="revision-export", className="operation-button"),
                    dcc.Download(id="revision-download"),
                    html.Div(id="revision-export-status", className="operation-help-text", role="status"),
                ],
                className="operation-subsection",
            ),
        ],
        className="analysis-section operation-section",
    )


__all__ = [name for name in globals() if not name.startswith("__")]
