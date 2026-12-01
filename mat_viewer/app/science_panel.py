"""Mounted controls for the scientific result drawer; requests use the v2 API."""

from dash import Input, Output, dcc, html


def science_controls():
    return html.Div([
        html.Button("Scientific workbench", id="science-open", type="button",
                    **{"aria-controls": "science-panel", "aria-expanded": "false"}),
        html.Span(id="science-available", role="status"),
    ], className="science-entry")


def science_panel():
    def field(label, control):
        return html.Label([html.Span(label), control], className="science-field")

    return html.Section([
        dcc.Store(id="science-sync"),
        html.Header([
            html.Div([html.H2("Scientific workbench", id="science-title"),
                      html.Div(id="science-source", className="science-source")]),
            html.Div([html.Button("Undo structural commit", id="science-undo", type="button", hidden=True),
                      html.Button("Redo structural commit", id="science-redo", type="button", hidden=True),
                      html.Button("Saved results and jobs", id="science-library-open", type="button",
                                  **{"aria-controls": "science-library", "aria-expanded": "false"}),
                      html.Button("Close", id="science-close", type="button",
                                  **{"aria-label": "Close scientific workbench"})], className="science-actions"),
        ]),
        html.Div(id="science-library", hidden=True, **{"aria-label": "Saved scientific results and jobs"}),
        html.Div([
            html.Form([
                field("Task", html.Select(id="science-capability", **{"aria-label": "Scientific task"})),
                html.Div(id="science-target-field", hidden=True, children=[
                    field("Second structure", html.Select(id="science-target")),
                ]),
                html.Div(id="science-fields"),
                html.Details([html.Summary("Parameter JSON"),
                              html.Textarea(id="science-json", spellCheck=False,
                                           **{"aria-label": "Parameter JSON"})],
                             id="science-json-editor"),
                html.Div([
                    html.Button("Run", type="submit", id="science-run", className="science-primary"),
                    html.Button("Cancel job", type="button", id="science-cancel", hidden=True),
                ], className="science-actions"),
            ], id="science-form", noValidate=True),
            html.Div([
                html.Div(id="science-status", role="status", **{"aria-live": "polite"}),
                html.Div(id="science-result"),
            ], className="science-results"),
        ], className="science-body"),
    ], id="science-panel", hidden=True, **{"aria-labelledby": "science-title"})


def register_science_panel(app):
    app.clientside_callback(
        """function(scene, state) {
            if (window.AtomaestroScience) window.AtomaestroScience.sync(scene, state);
            return window.dash_clientside.no_update;
        }""",
        Output("science-sync", "data"),
        Input("scene-tabs", "value"), Input("agent-state-store", "data"),
    )
