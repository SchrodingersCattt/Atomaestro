# WebGL crystal viewport

Set `MATTERVIS_VIEWPORT=webgl` before starting the Dash application. Open
`/` for the viewer, `/?workbench=1` for the full workbench, or `/viewer.html`
for a single offline document. The viewer snapshots all open scenes when
the document loads. Reload to pick up workbench edits. Camera and display
changes stay in each browser tab until reload. Save HTML downloads the
server scene snapshot, including coordinates and atom labels.

## Embed

```python
from mat_viewer.render.webgl import viewport_model, webgl_html

scenes = [viewport_model(backend, s["id"]) for s in backend.scene_options()]
fragment = webgl_html(scenes, backend.active_scene_id(), full_html=False)
```

Include the fragment in the initial HTML response of a trusted page that
allows inline scripts, or embed the standalone document in an iframe.
Set the height of `crystal-gl` in host CSS. The default is 560px.
Each element has an independent WebGL 2 context, shadow DOM and camera.
The page uses no remote scripts or interaction endpoints.

## Interaction and scope

Drag to orbit, use Shift-drag or right-drag to pan and use the wheel to
zoom at the pointer. Double-click resets the camera. Click two atom centers
to measure the displayed Cartesian separation in angstroms. Periodic copies
are included in the drawing count. This measurement uses the displayed
positions without a minimum-image correction. The spin counter reports
animation callbacks per second. The switch timer ends after submission to
WebGL and excludes compositor latency.

The viewer draws ball-and-stick models, optional displacement ellipsoids
with the loaded display policy, cell edges and cached coordination hull
edges. Missing cold topology is not calculated on a page request.

## Radii

Every drawn radius comes from the server payload, in Å; the viewer holds no
element radius table or radius of its own.

- Each entry of a model's `atoms` list has the atom's sphere radius at index
  7, from the [atom radius policy](agents/scene_api.md#atom-radius-policy)
  of every Python renderer, including atom-group and per-atom
  representation overrides.
- Each entry of `bonds` has its stick radius at index 9: `bond_radius` times
  the bond group's `radius_scale`, as in the Plotly and CPU paths. The
  model's `bond_radius` is the unscaled value.
- `cell_radius` and `edge_radius` size the cell and hull tubes.

Group visibility, colour, opacity and bond-group styles are not yet applied by
this viewer, and it still draws sticks to atoms shown as `ball` or
space-filling spheres.

Use the workbench for scientific analysis, editing and publication export.
The viewer requires WebGL 2 and keeps uploaded buffers for all open scenes.
