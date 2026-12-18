# ORTEP / thermal ellipsoid API

Atomaestro supports two ORTEP-style paths:

- `material="mesh", style="ortep"` for real interactive Plotly Mesh3d
  ellipsoids.
- `material="flat", style="ortep"` for publication-style billboards. In the
  Dash viewer this path includes a hidden Plotly 3D camera anchor; orbit events
  are converted back to the flat renderer's `view_direction`/`up` basis and
  refresh the embedded image. Static Matplotlib export remains unchanged.
  The anchor's `layout.scene.camera` is a Plotly camera (`eye`, `center`,
  `up`, and optional `projection`). A stored legacy `position` /
  `focal_point` camera is converted before that layout is built. A
  zero-length look vector uses the existing finite eye fallback. Non-finite
  components are left for Plotly to reject. The stored scene camera is not
  rewritten by the figure build.
  The publication raster is a paper image under that orbit scene. The scene
  background is transparent so the raster stays visible. An opaque scene
  background covers the drawing and leaves only the caption. The orbit
  anchor stores coordinates. An array-valued anchor already counts as
  geometry. A local viewer of this code also showed those columns as
  Plotly typed-array objects (`dtype` and non-empty `bdata`), which an
  array-length check does not see. The camera geometry check counts that
  payload. Marker opacity is not part of the check. A layout image does
  not stand in for missing coordinates, and its source is not compared
  with the scene, generation, or revision. A screenshot that matches the
  layout image currently on screen shows that this image is the visible
  picture. It does not show that the image belongs to the current scene,
  generation, or revision, so a visible but stale image is not evidence
  of the latest intent. The earlier parent-session
  camera toast was not captured with its live graph. A later parent
  session that did not report the toast does not assign that toast to
  this clause and does not clear it.

The CIF parser reads `_atom_site_aniso_U_*` into `atom["U"]`; missing
anisotropic data falls back to `_atom_site_U_iso_or_equiv`.

The viewer's **ORTEP displacement sizes** selector, the CLI option
`--ortep-adp-mode`, and the Python field `ortep_adp_mode` select the same policy.

| Mode | Displayed dimensions |
| --- | --- |
| `crystallographic` | Uses the measured tensor at the requested three-dimensional probability. Both the eigenvalue ceiling and hydrogen size floor are disabled. This is a scientific probability scale, not a visual cap. |
| `visual_clamped` | Scales tensors exceeding the largest-eigenvalue ceiling of 0.025 Å² for H/D or 0.08 Å² for other elements. Those ceilings are visual caps, not measured ADPs. The hydrogen display floor then applies; that floor is also a visual size. Heavy atoms use the 0.08 Å² ceiling. |
| `fixed_hydrogen_radius` (default when no mode is set) | Draws H/D as plain spheres at `ortep_hydrogen_radius` in Å, without axis, section, octant, or hatch marks, including sites without a measured ADP. The number is a display radius, not a measured ADP. Other elements still use the 0.08 Å² visual ceiling. Omitting the number uses 0.15 Å, the same default as the GUI. |

When neither `ortep_adp_mode` nor `ortep_hydrogen_radius` is set, every ORTEP
path (CPU/RenderPlan, the Plotly adapter, legacy Plotly mesh traces, flat
publication figures and their orbit payload, the standalone WebGL viewport,
and the GUI) resolves the size policy to `fixed_hydrogen_radius` at 0.15 Å.
Most H/D sites in X-ray structures ride on their parent atom, so their
displacement parameters are not measured; a plain sphere does not suggest
otherwise. Heavy atoms are drawn exactly as under `visual_clamped`. The one
resolution is `mat_viewer.render.ortep_policy.resolve_adp_mode`. A radius
without a mode also selects the fixed-H/D policy. An explicit mode is kept as
given, so saved presets and states that name `visual_clamped` or
`crystallographic` keep their meaning. A non-fixed mode ignores a stored
radius. All three modes preserve stored ADPs. At 50% probability, H with
Uiso = 0.200 Å² has a physical radius of 0.688 Å. The visual ceiling gives
0.243 Å before any display floor. Choose `crystallographic` for a figure whose
axes report measured displacement.

With the unset default, a plan whose visible H/D sites declare an anisotropic
tensor in the input (`atom["U"]` from `_atom_site_aniso_U_*`; an isotropic Uiso
does not count) adds one entry to `RenderPlan.warnings` (the CLI `--json`
`warnings` list):

> The input declares anisotropic displacement parameters for H/D sites. By
> default ORTEP draws H/D as fixed-radius spheres. To draw the measured H/D
> ellipsoids select --ortep-adp-mode crystallographic
> (ortep_adp_mode='crystallographic').

The notice is not emitted for riding (isotropic) H/D or when any mode or
radius is chosen explicitly. Earlier releases instead warned on every implicit
H/D ORTEP figure ("Confirm the H/D refinement model ...").

Flat and billboard outlines default to `ortep_outline_contour="marginal_2d"`,
the two-dimensional confidence contour `k_2D`. Set
`ellipsoid_silhouette` to draw the orthographic silhouette of the
three-dimensional probability ellipsoid, `k_3D`. At probability 0.5,
`k_3D / k_2D` is 1.306; at 0.3 it is 1.413. Both factors are probability
definitions, not visual caps. A fixed H/D radius is drawn at that display
radius on every figure.

Backend-neutral export receipts and Plotly HTML record `ortep_adp` with the
resolved mode, probability, applied ceilings, and any H/D radius rule.
CPU and Matplotlib PNG/SVG/PDF exports embed the record in the image description
or PDF subject. The GUI includes it in the downloaded ORTEP PDF and mesh PNG.

## Layers

- Pure math:
  `ellipsoid_principal_axes`, `ortep_mesh3d`,
  `ortep_billboard_polygon`, `ortep_principal_axis_segments`,
  `ortep_octant_shading`.
- Trace builders:
  `ortep_atom_mesh_traces`, `ortep_atom_billboard_traces`,
  `ortep_axis_dash_traces`, `ortep_octant_shade_traces`.
- Wrapper:
  `build_ortep_panel_figure`.

The render path branches on the `material` + `style` combination, so a
caller picks the visual language by setting two style keys; everything
upstream is shared:

```mermaid
flowchart LR
    U["ADP tensor U<br/>(measured Ucart or Uiso;<br/>missing = error or explicit sphere)"] --> AXES["ellipsoid_principal_axes<br/>(pure math)"]
    AXES --> MESH["material=mesh, style=ortep<br/>ortep_mesh3d (real 3D Mesh3d)"]
    AXES --> BILL["material=flat, style=ortep<br/>ortep_billboard_polygon (camera-facing)"]
    MESH --> MT["ortep_atom_mesh_traces"]
    BILL --> BT["ortep_atom_billboard_traces"]
    MT --> WRAP["build_ortep_panel_figure"]
    BT --> WRAP
    AXES --> AXT["ortep_axis_dash_traces<br/>(optional spokes)"]
    AXES --> SHADE["ortep_octant_shade_traces<br/>(optional shading)"]
    AXT --> WRAP
    SHADE --> WRAP
```

This is the same `math → trace builder → wrapper` shape used by
`cube`, `compass`, and `scene`: callers who outgrow the wrapper drop
one layer down, never monkey-patch the wrapper.

## Style keys

- `ortep_probability` — default `0.5`, matching the common 50%
  probability ORTEP convention.
- `ortep_mode_minor` — optional mode used only for minor / disordered
  atoms. When omitted, minor atoms use the same `ortep_mode` as the
  rest of the scene. Setting `ortep_mode_minor="ortep_axes"` renders
  minor atoms as unfilled projected ellipsoid outlines plus principal
  axes, which pairs cleanly with dashed disorder bonds in static
  crystallographic panels.
- `ortep_show_principal_axes` — draw the three principal-axis spokes.
- `ortep_axis_color`, `ortep_axis_linewidth` — principal-axis styling.
- `ortep_octant_shading`, `ortep_octant_shadow_color`,
  `ortep_octant_shadow_alpha` — optional flat publication shading hooks.
- `ortep_octant_hatching` — draw principal sections and the front-octant
  hatch. `ortep_mode="ortep_hatch"` turns this on together with the
  silhouette outline.

All styling remains caller-overridable via kwargs or the `style` dict.

## Principal sections

`visible_principal_hatch` in `render/ellipsoid_sections.py` is the shared
curve builder. `ellipsoid_hatch_primitive` (CPU, Matplotlib, and the GPU
line overlay), `ortep_octant_hatch_traces` (Plotly and HTML), and
`render_ortep_flat` (the flat publication figure) all consume it.

Each of the three principal sections keeps the arc with
`normal · view > 0`, where `view` points from the atom toward the camera.
The hidden half is omitted rather than trusted to a depth test, because a
translucent ellipsoid does not write depth and would otherwise show the
far curve. A section whose plane is perpendicular to the view is the
silhouette and is closed. Hatch arcs stay in the one octant that faces
the camera and end on the sections. A zero eigenvalue collapses to a
finite segment and does not produce NaN.

The curves are drawn at `HATCH_SURFACE_SCALE` (1.003) times the semi-axes
of the ellipsoid being rendered. That factor is a visual depth bias so
the stroke is not coplanar with the surface. It is not a probability
radius and it is not an ADP display cap.

Callers pass semi-axis lengths that already use their figure's probability
factor. Mesh, CPU, and Plotly bodies use the three-dimensional factor.
The default flat ellipse is the two-dimensional confidence contour, so
`render_ortep_flat` scales that tensor by `k_2D / k_3D` before sampling.
At probability 0.5 that ratio is about 0.766. `ellipsoid_silhouette`
keeps the three-dimensional semi-axes so the sections meet that outline.
Either scale is the figure's probability definition, not a size cap.
The tensor is the one selected by the ORTEP size policy before this scale.
