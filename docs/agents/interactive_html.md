# Interactive HTML

Plotly HTML is the interactive structure view. There are two products,
both written by `mat_viewer.render.html_export` and both carrying the
lattice compass plus the host API below.

| Product | Call | Use |
|---|---|---|
| Complete document | `interactive_html(figure)` or `mat-vis render -o figure.html --backend plotly` | Supplementary figure, direct open, or iframe |
| Embeddable fragment | `interactive_fragment(figure)` | Insert into a host page |

`full_html=True` is the complete document. `full_html=False` is the
fragment. `mat_viewer.render.plotly.interactive_document` is the
complete-document bytes API used by `render` and by preview activation.

Matplotlib writes projected 2D PNG, PDF, and SVG. It does not write
interactive HTML. The opt-in thumbnail API is
[preview_api.md](preview_api.md): `POST /api/v2/preview` and
`GET /api/v2/preview/activate/<ticket>`. Use that when a catalog page
wants a cached image and, later, one viewer. A page of live models uses
fragments.

## Boards of many structures

`mat-vis board` and `mat_viewer.render.structure_board` write one page of
rotatable cards without Plotly.js. `compact_scene(plan)` turns a RenderPlan
into centres, radii, palette indices and the camera, and `board_html(entries)`
builds the page. Use it for atom-and-bond scenes. Use Plotly HTML for
polyhedra, isosurfaces, ellipsoids, labels, hover text and the host API.
Every card is scaled to fit on its own, so sizes cannot be compared between
cards.

## Batching structure meshes

`mat-vis render --backend plotly -o view.html` and
`mat_viewer.agent.render(plan, backend="plotly")` batch large structures
automatically. The plan needs at least 400 batchable meshes (atoms, bonds and
periodic fade stubs, counted over all viewports) and no atom property
colouring. Smaller plans give the same document as before.

`batch_meshes` in Python is `None` (automatic, the default), `True` (always) or
`False` (never). The CLI flags are `--batch-meshes` and `--no-batch-meshes`.
An explicit true value requires Plotly HTML output. The automatic default never
raises or warns. `RenderResult.metadata["batch_meshes"]` records what was
applied. `--check` reports the requested value: `"auto"`, `true` or `false`.

`build_figure` and fragments do not batch unless you ask:
`build_figure(plan, interactive=True, batch_meshes=True)`.

Within a viewport, atom and bond meshes share a trace when they have the
same kind, the same exact RGBA (alpha included), the same flat or smooth
shading, the same surface sidedness and the same minor flag. This covers
opaque and translucent atoms and bonds, such as disordered sites.
Periodic fade cylinders group by the same key, so all opacity steps remain.
Vertex-coloured meshes, meshes whose role differs from their kind, marks,
lines, labels, isosurfaces and polyhedra keep their own traces.

With atom property colouring the option has no effect. The plan keeps its
property colour grouping. `render` then adds a warning to
`RenderResult.warnings`, which the CLI prints. `build_figure` does not warn.

This reduces trace setup and drawing overhead. Triangle counts and vertex
positions stay unchanged. Files can grow due to per-vertex hover text.
Overlapping translucent surfaces may composite slightly differently. A batched
document has no separate trace per atom or bond. To address or restyle single
primitives, pass `batch_meshes=False` or `--no-batch-meshes`.

Each merged trace carries `meta.mv_vertex_ranges`, a list of
`[semantic_id, start, stop]` entries with zero-based, half-open vertex
ranges. Triangle indices refer to the joined vertex array. The hover text
at each vertex gives its original semantic ID. A one-element group keeps
its original trace. The option does not change the Dash viewer or CPU export.

## Script policy

| `include_plotlyjs` | Meaning |
|---|---|
| `True` or `"inline"` | Plotly.js source is inside the file |
| `False` or `"shared"` | The file expects Plotly.js and the MatterVis helper to already be loaded |
| `"directory"` | A sibling `plotly.min.js` |
| `"cdn"` | A `cdn.plot.ly` script URL |

Omitted `include_plotlyjs` means inline for a complete document and
shared for a fragment. `"cdn"` is available only when the caller passes
it. `interactive_document` refuses `"cdn"` because that entry point is
the offline complete document (inline or a local `plotly.min.js`).

`write_shared_interactive_assets(directory)` writes `plotly.min.js` and
`mattervis-interactive.js`. `compose_host_page(fragments)` inserts the
fragments under one Plotly.js and one helper. The default inlines
Plotly.js. `include_plotlyjs="directory"` points at the sibling file
from `write_shared_interactive_assets`. `include_plotlyjs="cdn"` is the
explicit online page.

A fragment's default body is a sized `<div>` and one
`MatterVis.mount(...)` call. It has no `<html>` or `<body>` wrapper and
no Plotly script. Load order on the host page is Plotly.js, then
`mattervis-interactive.js`, then the fragments.

```python
from mat_viewer.render.html_export import (
    compose_host_page,
    interactive_fragment,
    write_interactive_html,
)
from mat_viewer.render.plotly import build_figure

figure = build_figure(plan, interactive=True)
write_interactive_html(figure, "si_figure.html")
```

`write_interactive_html(figure, path)` writes the complete document.
`interactive_fragment(figure, plan=plan)` returns the snippet. Pass the
`RenderPlan` when you have one so the payload records that plan's
display semantics.

```python
fragment = interactive_fragment(
    build_figure(plan, interactive=True),
    plan=plan,
    div_id="panel_a",
)
page = compose_host_page([fragment, other])
```

Give each fragment's parent a width and a height. The fragment fills
that box. A parent with no size does not call `Plotly.newPlot` until a
later resize gives it a size.

## What the figure contains

The figure comes from `build_figure(plan, interactive=True)`. Bonds,
the unit cell, styles, disorder opacity, labels, and the Plotly camera
are the ones that renderer already produced. The export payload is that
figure plus two records:

* `camera` (`mattervis.plotly-camera/v1`): `eye`, `center`, `up`,
  `projection` (`orthographic` or `perspective`), and `ranges` for x, y,
  and z. These are the scene camera and the deterministic axis ranges.
  The adapter does not pass CameraSpec `near`, `far`, or `fov_y_deg`
  through to Plotly, so the host record does not carry them.
* `style` (`mattervis.display-style/v1`): display fields already stored
  on the plan, including `representation`, `shading`, `view`,
  `display_mode`, `ortep_mode`, and `background`, when those values
  exist.

The payload schema is `mattervis.interactive-export/v1`.

```python
from mat_viewer.render.html_export import export_payload

payload = export_payload(figure, plan=plan)
```

Fragment trace defaults are unchanged: one mesh or line per primitive, the
existing tessellation, hover text, and trace identity. A fragment does
not call `Plotly.newPlot` while its container has no size.

## Host API

`MatterVis.mount(element, payload)` returns a viewer. On a complete
document the same viewer is `MatterVis.get(divId)` after the page runs.
Each method returns a promise.

| Method | Argument | Effect |
|---|---|---|
| `setCamera(camera)` | `mattervis.plotly-camera/v1` | Relayout the first scene's eye, center, up, projection, and axis ranges |
| `setStructure(payload)` | `mattervis.interactive-export/v1` | Replace the scene with that prepared figure |
| `setStyle(payload)` | The same export payload, which must include `style` | Replace the scene with a figure MatterVis already rendered under those display semantics |
| `setStyle(flags)` | `mattervis.display-style/v1` with only `background`, `show_cell`, `show_labels`, and `show_axes` | Recolour the paper, or hide traces whose `meta.mv_role` is already `unit_cell`, `atom_label`, or `axes` |
| `resize()` | none | Set the plot width and height to the container |
| `dispose()` | none | Drop the compass listeners, the compass SVG, and the Plotly graph |

`setCamera` ignores extra keys, including CameraSpec clipping distances.
`setStructure` rejects an array of traces. `setStyle` rejects a
representation, shading, or view change that arrives without a prepared
export payload, because those changes are new geometry.

Several mount calls on one page use one Plotly.js and one helper. Each
viewer has its own graph div, its own data, and its own compass SVG.
A container resize updates that viewer's layout. Orbit, hover, and the
compass on one viewer leave the others in place.

```html
<script src="plotly.min.js"></script>
<script src="mattervis-interactive.js"></script>
<section style="width:640px;height:480px;position:relative">
  <!-- interactive_fragment(...) -->
</section>
```

```javascript
const viewer = MatterVis.get("panel_a");
await viewer.setCamera(payload.camera);
await viewer.setStructure(nextPayload);
await viewer.setStyle(styledPayload);
await viewer.resize();
```

An iframe of the complete document is the single-file form. The
fragment is the form that shares the library and follows a container
inside a page the host already owns.
