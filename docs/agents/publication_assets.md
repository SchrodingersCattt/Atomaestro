# Annotation-free publication assets

`mat_viewer.render.publication_assets` builds backend-neutral geometry for a
CPU PNG, SVG or PDF and records the corresponding projection. It does not
interpret a chemical application, network type, label language or palette. Inputs are structures, existing atom-group selectors and explicit
world-space geometry.

## Transparent asset and projection sidecar

```python
from mat_viewer.render.publication_assets import render_publication_asset

render_publication_asset(
    "structure.cif",
    "asset.png",
    bare_asset=True,
    view_axis="c",
    px_per_angstrom=24.0,
)
# asset.png is RGBA with transparent background and no annotations.
# asset.projection.json records the exact final image coordinates.
```

`bare_asset_plan(plan)` returns a new plan with an alpha-zero background. Every
`TextPrimitive`, compass, title/label/legend and source-property colorbar is
removed. The CPU raster path also honours the explicit `bare_asset` flag, so
no later text/compass raster pass is possible.

`projection.json` contains:

- `world_to_camera`, `world_to_clip`, `world_to_pixel` and `pixel_from_ndc` 4x4
  matrices, and the final `RenderPlan` hash;
- `image_size_px`, `viewport_size_px`, `viewport_rect`, `viewport_offset_px`;
- orthonormal `camera_basis` vectors (right/up/forward/toward_camera);
- `px_per_angstrom` and its inverse for an orthographic image;
- a homogeneous-column-coordinate convention and top-left, y-down pixels.

The pixel maps describe the final PNG/SVG/PDF canvas. Multiply the matrix by
a homogeneous column vector and divide by the resulting `w`. The origin is
the outer top-left corner. Pixel `(i, j)` has its centre at
`(i + 0.5, j + 0.5)`, with y increasing downwards.
`projection_payload(plan)` itself is projection-agnostic: for a perspective
plan built elsewhere, the matrices need division by homogeneous `w` and
`px_per_angstrom` is `null`.

For a loaded crystal, the asset plan records MolCrysKit provenance as a
source digest when available and site and bond counts. This keeps the plan
hash independent of the live analysis object's memory address.

## Orthographic only

`build_publication_plan` and `render_publication_asset` produce orthographic
images only. `projection="perspective"`, or a `camera` whose `projection` is
`"perspective"`, raises `ValueError("perspective publication output is not
supported yet ...")`. The request is never silently rendered orthographic.
`require_orthographic_projection(projection)` is the shared check.

## Automatic framing

Without a `camera`, the view is oriented by `view_axis` or `hkl`
(`publication_orientation(scene, view_axis=..., hkl=...)` returns the
toward-camera and up vectors) and then framed against the primitives of the
**final** plan, after `bare_asset` stripping:

```python
from mat_viewer.render.publication_assets import (
    fit_camera_to_primitives, fit_plan_camera,
)

plan = fit_plan_camera(plan, framing_margin=1.12)         # every viewport
camera = fit_camera_to_primitives(camera, primitives, width=900, height=720)
```

The fit keeps the camera's view direction and up vector. It measures each
drawn primitive along screen right, screen up and view depth with
`mat_viewer.render.primitive_extent.primitives_axis_bounds`: analytic spheres
use centre ± radius (so per-atom radius overrides count), capped cylinders
their end discs, ORTEP ellipsoids their exact support
`|diag(L) Aᵀ e|`, and other meshes, lines and text anchors their points.
Primitives with zero base alpha are skipped. The target moves to the centre of
that box; `ortho_scale` is `max(half_height, half_width * height / width) *
framing_margin` (default `DEFAULT_FRAMING_MARGIN`, which also covers pixel
line widths), with a 0.5 Å minimum half-extent per axis. Near and far planes
enclose the whole box. `build_publication_plan(..., framing_margin=...)`
passes the margin through.

## Orthographic indexed views and physical scale

```python
render_publication_asset(
    "structure.cif",
    "indexed.svg",
    projection="orthographic",
    hkl=(1, 1, 0),
    px_per_angstrom=24.0,
)
```

`view_axis` supports the existing real/reciprocal `a`, `b`, `c`, `a*`, `b*`,
`c*` camera selection. `hkl=(h,k,l)` expresses a lattice-plane normal using
`inverse(lattice) @ (h,k,l)`, **not** `(h,k,l) @ lattice`. The latter would be
a real-space `[uvw]` direction and would be incorrect for non-orthogonal
lattices.

An explicit `px_per_angstrom` sets `ortho_scale = viewport_height_px /
(2 * px_per_angstrom)`. It therefore locks one strict physical scale across
several renders without pixel stretching or automatic camera zoom changes.
The automatic fit still centres the target on the drawn primitives, but the
scale is not enlarged to fit them: content outside the fixed window is
clipped. An existing orthographic `CameraSpec` may instead be provided; it is
used unchanged (`publication_camera(camera, px_per_angstrom=..., height=...)`
only replaces its `ortho_scale` when a scale lock is given).

## Atom and molecule style groups

The lightweight aliases below are adapted to the existing atom-group pipeline;
they do not create a mutable stylesheet inside an immutable `RenderPlan`.

```python
render_publication_asset(
    "structure.cif",
    "styled.png",
    atom_groups=[
        {
            "atom_indices": [0, 4, 8],
            "color_override": "#336699",
            "alpha": 0.35,
        },
        {
            "molecule_indices": [2, 3],
            "color_override": "#997755",
            "alpha": 0.9,
        },
    ],
    scalar_values=[0.0, 0.25, 0.5, 0.75, 1.0],  # example length only
    cmap="viridis",
)
```

The selector also accepts `elements` and `labels`, or the normal `selector`
mapping. Later rules win. `color_override` maps to `color`; `alpha` maps to
`opacity`. Scalar values are keyed explicitly by the final **display index**;
see `DisplayPropertyContext` in `atom_property_coloring.md` for the distinct
source-index property contract. Scalar values and the existing `AtomPropertyColorSpec` machinery
share the same range handling and colormap implementation. Scalar arrays must
contain one value per display atom, or one per connected molecule in a source
that already provides molecule indices. Per-atom group colour overrides
outrank scalar colours. Endpoint atom-group opacity also propagates to an
ordinary bond. The smaller endpoint scale caps the bond opacity, preserving a
lower disorder occupancy. An explicit bond-group opacity overrides both. Atom-specific `vdw` styling is independent of its opacity.

For ASE input, pass per-site `occupancy` and `disorder_group` arrays.
Use `assembly` to distinguish independent sets of alternatives. The loader
marks partial sites in competing groups of an assembly as unresolved and
preserves their occupancy for the opacity style. A nonzero group without
an assembly also carries explicit disorder information. A lone group-zero
partial site remains ordered. This display policy does not select a major
conformer or change the source occupancies.

## Display-only geometry primitives

Building a plan leaves the input scene's `bond_annotations` unchanged, so
callers can reuse a scene across renders. A `net_edges` record can provide either explicit endpoints or indexed nodes.
Use a world-space `radius` for cylinders. It is not converted to screen width.
`polyhedra` is accepted in the source scene as `{vertices, faces, color,
opacity, edge_opacity}` and follows the same flat/unlit material/depth path as
existing coordination shells. Custom network-edge annotations receive a
`net-edge:<index>` identifier by default (nonempty caller-provided identifiers
are preserved), so they do not collide with the ordinary `contact:<index>`
annotations on covalent bonds or hydrogen bonds.

```python
render_publication_asset(
    "structure.cif",
    "geometry.png",
    net_edges={
        "nodes": [[0, 0, 0], [3, 0, 0]],
        "edges": [[0, 1]],
        "radius": 0.04,
        "color": "#4A6B7A",
        "alpha": 0.65,
    },
    dashed_contacts=[
        {"start": [0, 0, 0], "end": [3, 0, 0],
         "color": "#4A4A4A", "dash": [3.0, 2.0]}
    ],
)
```

The result uses the original opaque Z-buffer and per-pixel transparent fragment
compositor, not a centroid painter sort. Geometry does not assert chemistry.
A two-colour dashed record is rejected with a clear error rather than restarting
dash phase at the middle; send separate continuous-colour records instead.

## Repeat, clipping and complete components

```python
render_publication_asset(
    "structure.cif",
    "cropped.png",
    supercell=(2, 1, 1),
    plane_bounds={"hkl": (1, 0, 0), "range": (0.0, 0.5)},
    complete_molecules=True,
)
```

- `supercell=(na, nb, nc)` uses the established `repeat` transform, keeping
  bond/image metadata. It is a display operation, not a source revision.
  With boundary replicas on (the default) the block is closed like a single
  cell: sites at fractional 0 also appear on the far faces, edges and corners
  of the block. The default periodic fade then adds outward stubs on all six
  faces, so the fitted camera target is the block centre. A strict view
  (`include_boundary_replicas=False`, or `complete_molecules=False`)
  repeats only the home sites, and for it an unset `fade_periodic_bonds`
  resolves to off with one notice in the plan warnings; pass
  `render={"fade_periodic_bonds": True}` to draw the stubs.
- `fractional_bounds=(lower3, upper3)` selects atoms in an axis-aligned
  fractional range of the current lattice.
- `plane_bounds={"hkl": (...), "range": (lo, hi)}` selects hkl-projected
  fractional coordinates. `slab` accepts the existing slab parameters
  (`miller`, optional `layers`, `min_thickness`, `vacuum`). Indexed views and
  crops use the slab lattice. A slab rebuilds the cell from the source and
  cannot be combined with a nontrivial `supercell` in the same call.
- `materialise_asset_scene(..., representation="ball_stick")` uses the same
  bond-endpoint policy as `prepare_render`. Sphere-only representations omit
  extra bonded endpoints. A strict `ViewSpec(include_boundary_replicas=False)`
  suppresses boundary copies even when `complete_molecules=True`. Only finite,
  rank-zero seeds undergo fragment completion through the authoritative
  connectivity graph, with an explicit error if the walk fails to converge
  within the configured bound. Clipping an extended network, or a component
  lacking rank metadata, does not claim complete molecules: it returns the
  authoritative crop and records a warning instead of blindly traversing it.

## CLI

```console
mat-vis render structure.cif -o asset.png --backend cpu --bare-asset
mat-vis render structure.cif -o indexed.png --hkl 1 1 0 \
  --px-per-angstrom 24 --projection-json indexed.projection.json --json
mat-vis render structure.cif -o styled.png --asset-config asset-options.json
```

The asset config is a JSON object using the keyword arguments above. Choose
one of `camera`, `view_axis` or `hkl`. The flags `--hkl` and
`--px-per-angstrom` override the corresponding JSON keys. With an automatic
camera, the general CLI supplies the direction and the final primitives set
the framing. Explicit position, target, clipping and scale controls keep
the general camera. The asset adapter takes the shared `RenderSpec`, then
applies `render_spec` fields from JSON. Bare mode always hides decorations.

Set `--projection-json PATH` to write the sidecar directly at that path.
Keep the source, configuration, image and projection destinations distinct.
The asset path requires the CPU renderer. It rejects perspective projection,
explicit batch rendering, overlays and source property colouring. Supply
`scalar_values` in the JSON object for display-indexed colours.
