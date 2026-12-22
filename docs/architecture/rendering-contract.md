# Physical-scale rendering contract

Status: normative. Tracking issue: #427. The conformance suite in
`tests/conformance/` measures every backend against this contract. Its
ledger (`tests/conformance/ledger.py`) lists where the code does not meet
the contract yet. A ledger entry describes a known defect. It does not
exempt the backend from the contract.

## Units

Structural geometry is defined in ångström (Å) in world space:

- atom radii, including artistic display radii, which are given in Å or
  as dimensionless multipliers of a radius in Å;
- bond radii;
- unit-cell edges and every other structural stroke or surface.

Structural geometry passes through the same camera transform as the atom
centres. It is never given a size in screen pixels or points.

Annotation UI may be screen-sized: text and labels, selection and hover
indicators, compass and axis keys, colour bars and controls. A picking
target may be larger than the drawn atom. It must not change the drawn
size.

## Projection

Let `s` be the scale in **logical pixels per ångström**.

- **Orthographic.** A point `p` projects to
  `(W/2 + s·(p−T)·right, H/2 − s·(p−T)·up)`, with `T` the camera target.
  An atom of radius `r` has diameter `2·r·s`. A bond of radius `b` has
  width `2·b·s`. An in-plane separation `d` projects to `d·s`. An edge
  of length `L` at angle `θ` to the image plane projects to `L·s·cos θ`.
  For a `RenderPlan`, `CameraSpec.ortho_scale` is the half-height of the
  view in Å, so `s = H / (2·ortho_scale)`.
- **Perspective.** The geometry is projected at its actual depth. With
  the eye at distance `D` from the target and focal length `f = s·D`, a
  point at depth `z` maps with scale `f / z`. The silhouette of a sphere
  is the projection of its tangent cone. On the optical axis its diameter
  is `2·f·r / √(D² − r²)`. Off axis the silhouette is an ellipse. A bond
  is measured across its silhouette.
- **Zoom** changes `s` uniformly for every structural length. **Reset**
  returns to the same `s` as before the zoom.

## Default view

A view with no explicit camera depends on the drawn geometry only. With a
cell it is `axis_tilt`: a lattice axis and sense chosen by scoring the 12
candidates as drawn, a real lattice vector standing vertical (`c` for
`a`, `a*`, `b`, `b*`; `b` for `c`, `c*`), and a constant 2 degree yaw and
pitch (candidates within a 0.05 score margin of the best are taken in the order `c*, a*, b*, c, a, b`). The score runs on a fixed 420 x 360 reference canvas, so the choice
does not change with the output size or `--scale`. The frame is centred on,
and sized to, the projection of the drawn atoms, bonds, fade stubs and cell
box (margin 1.12). Projection is orthographic by default. A periodic crystal
is scored with its cell edges even when the box is not drawn, so the display
toggle never turns the structure; the frame fits only what is drawn. The box is
on by default only for a periodic `unit_cell` view, because a box around a
formula or asymmetric unit reads as the content of the cell (use
`unit_cell` for cell contents, or `--show-cell` / `show_cell=True` to force
it). See
[`../agents/viewpoint_api.md`](../agents/viewpoint_api.md).

## Sampling is not scale

Device pixel ratio, export DPI, supersampling and `--scale` change how
densely the image is sampled. They never change `s` in logical pixels.
Measurements are normalised to logical pixels before they are compared.

- Vector output converts explicitly: `1 logical px = 72/96 pt` at the
  96 dpi reference used by the CPU vector backend.
- A terminal cell is not square. The terminal viewer sets
  `columns_per_angstrom` and draws rows at half that density. The suite
  takes a nominal cell of 8 × 16 logical pixels and allows one cell of
  quantisation.

## Linked panels

Panels that are linked, or rendered with a uniform scale, share one `s`
in logical pixels per ångström, before and after a group zoom, resize or
refit. The group is fitted jointly. A panel is never normalised to its
own box. Panels of different pixel size therefore show the same `s`, not
the same world half-height.

## No floors, caps or fixed-size impostors

A structural size is not clamped to a minimum or maximum pixel value. It
is not replaced by a marker or stroke of constant screen size. Pixel
quantities at the rasterisation boundary (marker size, line width, glyph
extent) are derived from the projection of the geometry at the current
`s`.

## Atom labels

Labels are annotations: their size is screen-sized (`TextPrimitive.size_pt`,
points at 96 dpi), their anchor is an atom centre in Å. They follow one
contract in every backend that draws them
(`mat_viewer/render/overlay/labels.py`, `label_visibility.py`).

**Visibility, defined once.** A label is shown if and only if its atom is
visible in the final image. For each atom the plan stage samples 32 equal-area
points of the projected disc (the atom's bounding disc; ellipsoids use their
longest semi-axis). A sample is *on the atom* where the view ray meets the
atom's own sphere or ellipsoid. It is *visible* when it lies inside the canvas
and no other opaque atom or bond cylinder has a surface nearer to the camera
on that ray. The atom is visible when at least 25% of its on-surface samples
are visible. The atom's own surface and the bonds that name it in
`atom_indices` never hide it. Translucent geometry (alpha below 1, periodic
fade stubs) never hides anything, and a translucent atom is itself visible.
Opaque meshes other than atoms and bonds are not modelled and are counted in
`unmodelled_occluders`. A shown label is drawn whole and on top of structure.
`TextPrimitive.depth_test` is `False` for atom labels because the decision
was made at plan time; the anchor depth test of the earlier renderers culled
every label of an opaque atom, since the atom's own front surface is always
nearer than its centre.

The 25% threshold is a choice: an atom with a quarter of its disc showing is
still identifiable by its label, while a label for an atom that is almost
entirely behind another atom would point at the wrong thing.

**Placement.** After the camera and the output size are final, each shown
label's ink box (DejaVu Sans, the file matplotlib bundles, measured at 4x and
scaled back) takes one slot around its atom's projected disc: eight compass
slots touching the disc and five on the atom (the latter only when the text
colour contrasts 4.5:1 with the atom colour). A slot is acceptable when the box
is inside the frame, meets no drawn cell-edge segment (inflated by half the
line width), overlaps no other box (1 px margin) and hides less than 10% of
every other visible atom's disc. Among acceptable slots the cost is the
covered atom fraction, plus 8 times the fraction of the box lying on any drawn
bond cylinder (the atom's own bonds and fade stubs included; sampled on an 8x4
grid), plus 0.02 times the slot rank. The bond weight makes a single covered
sample (1/32) outweigh the whole rank term, so bonds decide before compass
order. Bonds are soft: they never drop a label; `label_bond` counts placed
labels whose box is at least 10% on bonds. Choice order and tie-breaks are fixed, so
the result is deterministic. A label with no acceptable slot is dropped and
counted; it is never drawn over an atom, a label or an edge. Units are final
output pixels before supersampling: `--scale` changes sampling, not the
layout. The layout is stored in the plan (`offset_px`, `label_origin_px`,
`label_slot`, `label_status`) with a key of the camera and canvas it was
computed for; a backend recomputes when the key no longer matches. The pure
function `label_layout(plan, camera, canvas)` returns the placed boxes and
the counts without touching the plan.

**Colour.** One text colour per render, chosen from the background by
contrast ratio, not from the element.

**Backends.** Backends take positions from the layout and do not decide
visibility or placement themselves. CPU raster, CPU vector (SVG/PDF) and
Matplotlib draw each label at its stored origin. Plotly places 3D text by
compass position, so it receives the slot direction and the same size, not the
pixel position. The conformance suite
(`tests/conformance/test_label_conformance.py`) checks that each drawn set
equals the shared set and that positions agree. Its ledger holds the backends
that do not follow the layout yet: GPU (text primitives rejected), the numba
batch kernel, the legacy Dash trace path and the standalone WebGL viewer.

## Marks and depth fading

Outlines, halos, occupancy sectors and dashed bonds have sizes in Å, like the
atoms they belong to. `render/atom_marks.py` compiles them once, after the
camera is known, into unlit camera-facing meshes in the plan. The CPU raster,
SVG/PDF and Matplotlib backends draw those meshes without mark-specific code.
An outline lies inside the silhouette, so it does not change the drawn size of
an atom. Under perspective a mark follows the tangent circle of the sphere. A
backend that turns the camera (Plotly) shows the marks of the initial view and
the plan warns; the GPU backend rejects them. `RenderSpec.depth_fade` changes
colours only and is resolved in the plan as well.

## Disorder

`mat_viewer.disorder` owns disorder. It resolves each structure once, at
load, into one record per atom: assembly, alternative (none for an ordered
site), occupancy and provenance (`cif_part`, `symmetry` or `inferred`).
CIF PART tags come first; partial sites without them are grouped from
geometry and occupancy, including rotors on a fully occupied non-metal
centre. No element, compound or label rule decides, and labels only break
ties.

Inferred groupings are ranked by: fewest narrow angles; then the bonds kept,
less the local strain (neighbour directions at each centre away from the most
spread arrangement for their number, and unequal lengths among bonds between
the same two elements); then element balance and crowding. The grouping is
reported as `disorder_inferred`, or `disorder_inferred_ambiguous` when it is a
compromise, when the search ran out of budget, or when a grouping that draws
different bonds scores within one ideal bond of it. Backends and the TUI ask three questions and do not
read `occ`, PART tags or loader flags for the answer:

- `may_bond(a, b)` is false only for two different alternatives of one
  assembly. Alternatives of a site bond to the ordered atoms around it.
- `atom_opacity(atom, policy)` is the occupancy of a disordered atom and
  opaque for an ordered one. A lone partially occupied site is ordered.
- `bond_opacity(a, b, policy)` is the lower occupancy of the disordered
  ends, and opaque between ordered atoms.

Explicit atom-group and bond-group opacity take precedence, and the
`disorder` render modes are applied by the same functions. `sector` draws the
sites opaque and shows `1 - occupancy` as an empty sector. The standalone
WebGL viewer carries the same alpha per atom and bond. The GPU backend has no
blending: it refuses a plan with faded primitives with `GPUUnsupportedError`
instead of drawing them opaque. Terminal glyphs do not fade.

## Unsupported scales

A backend that cannot represent a requested scale or projection reports
it. It raises an explicit error or warning that names the limit, or it
renders through a compliant fallback. It never restores fixed-pixel
geometry silently. A reported limit still counts as a ledger entry until
the backend meets the scale.

## Inventory and status

Generated test status is in the suite's terminal summary and its JSON
report (`scale-conformance.json` in pytest's base temporary directory,
or `$MATTERVIS_CONFORMANCE_REPORT`). Status is at the time of writing.

| Backend id | Path | Structural sizes come from | Status |
|---|---|---|---|
| `cpu_raster` | `render/cpu/raster.py` | analytic spheres and cylinders, radii in Å | meets the contract (pixels); linked panels of different size fail |
| `cpu_vector_svg` | `render/cpu/vector.py` (SVG) | projected mesh polygons in Å | meets the contract (path geometry) |
| `cpu_vector_pdf` | `render/cpu/vector.py` (PDF) | same scene as SVG | no adapter yet |
| `matplotlib` | `render/matplotlib.py` | circles and cylinder strokes from the camera; `max(0.35 pt)` line floor | meets the contract at the tested scales; linked panels of different size fail |
| `cpu_batch` | `render/cpu/batch.py` (`fast_cli`, `fast_animation`) | drawn radius from `render/radius.py` (the rule every path uses); bond half-width `max(0.5 px, …)` | meets the contract at the tested scales |
| `gpu_packets` | `render/gpu_packets.py` | sphere and cylinder packets in Å; lines `_GPU_LINE_WIDTH_PX = 1` | meets the contract (packets) |
| `gpu_raster` | `render/gpu.py` | instanced analytic shapes | measured only where a WebGPU adapter exists |
| `plotly_plan` | `render/plotly.py` | Mesh3d in Å; lines as Scatter3d `line.width = width_px` | meets the contract (trace geometry) |
| `plotly_legacy_mesh` | `render/figures.py`, mesh material | Mesh3d spheres, bonds and cell tube in Å | meets the contract (trace geometry) |
| `plotly_legacy_flat` | `render/figures.py`, `material="flat"` | atoms are Scatter3d markers at `flat_visual_pixel_scale` (30 px/Å, 3 px floor) | fails: fixed marker size |
| `plotly_legacy_fast` | `render/figures.py`, `fast_rendering` | Scatter3d markers and lines sized from the fitted viewport, 1.5 px bond floor | fails: fixed marker and line size under zoom |
| `terminal` | `tui/` | centres at `columns_per_angstrom` (0.25–32); atoms are single glyphs | centres and cell meet the contract; atom size fails; 50 columns/Å is rejected |
| `webgl` | `render/webgl.py`, `assets/crystal_gl.js` | per-atom drawn radius and bond radius shipped by `viewport_model` (`render/radius.py`); cell tube 0.025 Å; scale fitted to each scene | browser test in CI; atom and bond sizes meet the contract; px/Å is reached through the viewer's own zoom |
| `flat_ortep` | `ortep/flat_render.py` | ADP ellipses in Å; bond width `max(1.0, 12·bond_radius)` pt | no adapter yet |
| `ortep_orbit` | `frontend/assets/ortep_orbit.js` | line widths with `max(1, …)` px floors | no adapter yet |
| `preview` | `render/preview*.py` | routes plans to the CPU or GPU backend | no adapter yet |
| `interactive_html` | `render/html_export.py` | the legacy Plotly figure, drawn by plotly.js | no adapter yet (trace geometry is covered by the `plotly_legacy_*` rows) |
| `vtk_cube` | `render/vtk_cube.py` | experimental VTK actors | no adapter yet |

Plotly rows are checked at the projected-primitive level. World-space
meshes are projected by the suite's oracle. Scatter3d markers and lines
are taken at their constant pixel size. plotly.js rasterisation itself is
not measured.

Cell edges are checked for length and position only. Their stroke width
is still a pixel value (`RenderSpec.cell_width_px`) in the RenderPlan
backends. It has no Å equivalent yet, so the suite does not check it.
