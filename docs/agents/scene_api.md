# Programmatic scene API

For automation scripts that bypass the Dash UI and drive `build_figure`
directly. The scene API is the lowest-effort path from a CIF (or an ASE
`Atoms`) to a publication-ready Plotly figure of crystal/cluster
geometry.

## Pipeline at a glance

```mermaid
flowchart LR
    CIF["CIF file<br/>or ASE Atoms"] --> LOAD["loader<br/>+ MolCrysKit analysis<br/>(PBC unwrap, mol grouping)"]
    LOAD --> RAW["raw_atoms"]
    RAW --> BUILD["render.assembly<br/>build_scene_from_atoms<br/>(display_mode + H filter)"]
    BUILD --> SCENE["scene dict<br/>{draw_atoms, bonds, cell, style}"]
    SCENE --> SKIN["apply_element_colors<br/>(in-place scene re-skin)"]
    SKIN --> UV["uniform_viewport<br/>(optional, for N-up grids)"]
    UV --> FIG["build_figure"]
    FIG --> OUT["Plotly Figure"]

    BUILD -. "cluster mode skips<br/>formula-unit + periodic images" .-> SCENE
```

- `display_mode="cluster"` is the only path that bypasses formula-unit
  trimming and periodic image generation. Every MolCrysKit site is drawn
  once at its stored position, where MolCrysKit keeps each molecule
  contiguous. Bonds are the MolCrysKit `BondRecord` edges whose signed
  image shift joins two drawn sites. Atomaestro does not perceive bonds
  itself in this or any other mode.
- `apply_element_colors` mutates the scene it is given; pass the same
  dict to several scenes if you want them to share a palette.
- `uniform_viewport` is only needed when you want N panels to render at
  the same length-per-pixel; single-figure callers can skip it.

## Primitive-cell boundary policy

`CellBoundaryPolicy` and `cell_clip_planes` in `mat_viewer.render.cell_clip`
are a visual clip of one primitive cell. The domain is the fractional
parallelepiped between faces 0 and 1, including the boundary planes. It is
not a repeated supercell and it does not change source coordinates or the
bond graph. `"none"` leaves geometry uncut. `"surface"` clips the
isosurface only. `"strict"` also clips atom spheres and bond tubes. Cuts
are uncapped: a plane does not invent a face. Skew and left-handed cells
use the same inward half-spaces; the outward direction is the reciprocal
column, and the stored normal points into the cell. Scaling the lattice
scales the domain. A point one primitive translation outside the cell is
outside, including after a repeat.

`render_cube_figure` is the only installer of these planes. It attaches
them to VTK mappers. CPU, Plotly, and the interactive viewer do not apply
the policy and do not claim the same pixels. See the cube API for the
figure entry, the camera frame, and the difference between this
parallelepiped and a camera-facing cell outline.

## Periodic boundary of the drawn set

`mat_viewer.scene.boundary.resolve_scene_boundary(scene)` resolves the
periodic boundary of what a scene draws. It works on the periodic bond graph
whose nodes are `(source site, integer image)` pairs, read from each drawn
atom with `source_image_identity`, and whose edges are the canonical
MolCrysKit `BondRecord`s in the same frame (`display_bond_records`). It does
not test atoms against a cell and has no display-mode allow-list, so unit
cell, formula unit, asymmetric unit, cluster, crop, slab and supercell scenes
follow one rule:

- Extended component (periodic rank 1, 2 or 3): every canonical bond from a
  drawn node to a partner node that is not drawn, and that no drawn bond
  already covers, is one cut. A drawn partner is never cut. A bond whose
  image shift is non-zero along a non-periodic axis (`pbc` false), or whose
  partner image along such an axis is not 0, is not a periodic neighbour.
- Finite component (rank 0: molecule or molecular ion): never a cut. A
  drawn node whose bonded partner node is not drawn is reported in
  `diagnostics.incomplete_finite_bonds`. Completing a finite molecule stays
  with the display mode or transform that drew it; the completion contract
  per mode is listed with the display modes below (the asymmetric unit is
  never completed).
- Isolated sites have no bonds and no cuts.

The result is an immutable `ResolvedBoundary`: `drawn_nodes` (node and drawn
atom indices), `cuts` (`BoundaryCut`: start and partner nodes, Cartesian
start at the drawn atom and end at the partner image, start atom index and
drawn stand-ins of the partner site) and `diagnostics` (incomplete finite
bonds, drawn atoms without an identity, malformed or unranked records).
`to_payload()` returns the same data as plain JSON for other viewers. The
accessor computes the result on every call; it is not cached on the scene.
Visibility (`show_hydrogen`, `_render_visible`, `show_minor`, atom-group
opacity) is a render policy applied by the periodic fade, not by the
resolver. `boundary_scene_eligible(scene)` is the cheap scene gate: a
lattice, a periodic axis, canonical bond records and an extended component.

The display-only periodic fade (`fade_periodic_bonds`) draws one outward
stub per visible cut. The switch has three states: `True` and `False` are
explicit and win in every scene; unset (`None` or absent, the default of
`RenderSpec`, `prepare_render`, publication assets and the CLI flag) is
resolved per scene by `mat_viewer.render.periodic_fade.resolve_periodic_fade`.
Unset is on, except for a strict cell (boundary replicas disabled:
`include_boundary_replicas=False`, `--no-boundary-replicas`, publication
assets with `complete_molecules=False`, or a repeat of such a scene), where
it is off: there the cuts lead to the omitted face sites and would fade
inside the drawn cell box. When the strict default switches off a scene that
has at least one cut, `RenderPlan.warnings` (CLI output and `--json`) carries
one notice: "periodic bond fade is off by default for a strict cell
(boundary replicas disabled): bonds to the omitted face sites are not drawn;
pass --fade-periodic-bonds (fade_periodic_bonds=True) to draw them fading".
The legacy `mat-vis` Plotly/Matplotlib CLI path, which has no plan warnings,
raises the same text as `PeriodicFadeDefaultWarning`; the Dash app shows it
on its status banner. No notice is given for
scenes without cuts or when the switch was set explicitly. The resolved
switch also decides the Plotly fade cache key. The shipped style, config
and preset defaults are unset (`null`); a preset, config file or scene
state that stores `true` or `false` stays explicit. The notice counts only
stubs that would be drawn (after the start and partner visibility
filters). The Dash workbench follows the same default (see
`docs/agents/dash_service.md`). See
[visibility toggles](../cli.md#visibility-toggles) for the opacity rules.

## Builders

### `mat_viewer.agent.load_structure(..., bond_scale=None, bond_thresholds=None)`

The agent-facing loader exposes MolCrysKit's global bond-perception coefficient
and optional element-pair thresholds for CIF and ASE-readable inputs. A positive
explicit `bond_scale` and a mapping such as `{("Zn", "N"): 2.5}` are forwarded
through canonical loading, molecule grouping, PBC unwrapping, and scene
construction. Omit them to retain the configured defaults. The CLI exposes the
same controls as `--bond-scale` and repeatable `--bond-threshold Zn,N=2.5`.

ASE-readable frames with an integer `molecule_index` array constrain
MolCrysKit bond perception to each source group. Disconnected parts of a group
may become separate components; sites from different groups are not merged.
IDs may be non-contiguous, and the original per-atom array remains available
in the bundle. Component membership and bond endpoints, including periodic
image shifts, stay on that original frame. Frames without this array retain
whole-frame bond perception. `identify_molecules` does not yet take that
array. It does take `exclude_indices`, and the loader uses that on the
full frame so bond endpoints stay MolCrysKit's frame indices. Slicing,
and a rewrite of partition-local `atom_indices`, `bond_pairs`, and
bond-record `left` / `right`, is only the fallback for an identifier
with neither `exclude_indices` nor a partition parameter. Another
bond-record field that still holds a slice-local index is rejected.
If the identifier grows an explicit `molecule_indices` or
`source_partitions` parameter, the loader forwards the array once.

CIF bundles retain `source_sha256` from the original bytes. A renamed upload
has the same checksum. In a render plan each atom primitive carries its
MolCrysKit `site_id` and each chemical bond carries endpoint `site_ids`,
`source_atom_indices` and the signed `right_image_shift` from the first
endpoint to the second. Draw-list indices identify visible copies.

For CIFs with opposite, equally distant periodic contacts, the loader
uses the original CIF image when MolCrysKit reports a home contact for
every edge of that component and every alternative is its opposite.
This keeps supercell placement independent of neighbour order. The source
site identifiers and all signed contact records are retained. Finite
molecules crossing a cell face keep their continuous image.

A complete `MolecularCrystal` uses the same scene builder in formula-unit,
asymmetric-unit and unit-cell modes. To render a cluster, pass a loaded
bundle or a scene that includes the caller's selection. Existing scene
mappings keep their selected display mode.

`RenderSpec(disorder="opacity")` weights loader-confirmed disordered sites
by occupancy. A bond takes the lower endpoint occupancy. A lone group-zero
partial site stays opaque. `disorder="none"` draws both atoms and bonds
opaque while retaining the classification. Explicit atom and bond group
opacity takes precedence. An omitted policy inherits the scene style.

### Auxiliary cells

`agent.prepare_render` and `agent.render` accept `cell_overlays=[...]`.
The same list may be stored in a scene under the `cell_overlays` key; an
explicit argument wins. Each entry supplies an ID, a 3 by 3 world-space matrix,
an optional origin, color, width, dash pattern, alpha, and depth-test flag.
Auxiliary cell corners participate in automatic camera fitting.

These cells are annotations only. They do not change the structure's canonical
lattice, atom coordinates, bonds, or periodic-image policy. See
[`cell_overlays_api.md`](cell_overlays_api.md) for the schema and examples.

### Display-only bond annotations

`prepare_render(scene, ...)` accepts optional `scene["bond_annotations"]`. Each
entry specifies a unique `id`, Cartesian `start` and `end`, optional
`atom_indices` for provenance, and an optional `style` mapping (or
`mat_viewer.render.BondStyle`) with `color`, `opacity`, `width_px`, pixel `dash`,
and `depth_test` fields. For example:

```python
scene["bond_annotations"] = [{
  "id": "continuity:H42-X17",
  "start": [0.0, 0.0, 0.0],
  "end": [1.2, 0.0, 0.0],
  "atom_indices": [42, 17],
  "style": {"color": "#777777", "opacity": 0.4,
        "width_px": 2.0, "dash": (8.0, 6.0)},
}]
```

Annotations compile to native depth-tested line primitives. They do not enter
`scene["bonds"]`, create chemical bonds, or affect component identities or bond
statistics. The caller owns any temporal continuity rule that selects entries.

### `mat_viewer.scene.build_scene_from_cif(...)`

Builds a scene from the CIF loader used by Dash uploads, the catalog,
`mat-vis render` and `agent.load_structure`. The resulting dict is consumable by
`mat_viewer.renderer.build_figure`. When the preset does not supply a
camera or `view_direction`, `mat_viewer.viewpoint.recommend_view` chooses
the initial direction with `axis_tilt`, scored on the plan of the bundle's
initial display state like `mat-vis render`; see
[`viewpoint_api.md`](viewpoint_api.md). A scored coordinate set with fewer than three
singular vectors, including one point, keeps the vectors that exist and
fills the missing axes with the coordinate axes so scoring can finish.
A coordinate axis parallel to a vector already kept is not added again.
Fewer than three non-hydrogen major atoms keep the fixed fallback
direction `(0.174, 0.985, 0)` and up `(0, 0, 1)`. This is a geometric
limit of the decomposition, not an element rule. Honours `display_mode`:

- `formula_unit` (default) — single formula unit centred in the cell.
  Per-species counts come from MolCrysKit's
  `StoichiometryAnalyzer.get_simplest_unit()` (unit-cell species counts
  divided by their GCD), not Atomaestro-local hard-coded heuristics.
  An extended connectivity regime (`MolecularCrystal.get_connectivity_report()`,
  rank 1–3, coordination edges included) folds the extended component's
  displayed centres into the home cell so a cell overlay does not show a
  one-sided exterior halo. A finite molecule in that same cell stays whole:
  a MolCrysKit molecule of at least two atoms whose periodic-component rank
  is 0 keeps the formula-unit image, including a molecule that crosses a
  face. A molecular regime keeps the formula-unit unwrap for every molecule.
  Scenes saved before the report existed still use the inorganic composition
  fallback for sites that are not finite molecules.
- `unit_cell` — every atom of the conventional cell, with PBC bond
  imaging. When MolCrysKit canonical bond records are available, every
  manifested boundary-fragment image receives the corresponding canonical
  edge instances. This preserves the chemistry of a whole boundary replica
  without re-perceiving bonds on display atoms. The view also includes one
  adjacent periodic image for sites within `0.03` fractional units of a cell
  face (`0.99 -> -0.01`, `0.01 -> 1.01`). If any member of a known molecule
  triggers an image, the complete molecule is translated. Image shifts are
  unioned per member; face signals from different members are never combined
  into an unsupported diagonal image.
  An extended connectivity regime uses a lattice unit-cell contract for
  the extended component. Each of those crystallographic sites is wrapped
  into the home cell and, when boundary replicas are on, copied to the
  symmetric face, edge, and corner images at 0 and 1. A finite molecule
  in the same cell is not wrapped one site at a time. It keeps the
  molecular placement below, so a molecule that crosses a face is drawn
  in one piece and may protrude outside the box. Molecular unwrap of the
  framework and spanning-bond context images (the shell at fractional
  `-0.5`) are not drawn. With boundary replicas off, every site, including
  a finite molecule, is wrapped into the home cell and does not grow a
  bonded-image shell outside the cell. That strict wrap is what cuts a
  molecule on a cell face.
  Stick-capable styles (`ball_stick`, `stick`, `wireframe`, `ortep`,
  `flat_illustration`) draw
  every MolCrysKit neighbor-list edge whose manifested length matches
  `BondRecord.distance`. `role` is `"covalent"` or `"coordination"` and is
  copied onto `scene["bonds"]`; Atomaestro does not reclassify elements to
  decide which contacts are sticks. A half-cell contact keeps the displayed
  centres instead of an ambiguous minimum-image end outside the cell.
  `scene["connectivity_regime"]` is `"molecular"` or `"extended"`, and
  `scene["connectivity_rank"]` is the report's `max_rank`. Ball,
  space-filling, and `vdw` styles do not stroke the bond list. Sphere sizes
  follow the [atom radius policy](#atom-radius-policy).
  `flat_illustration` draws filled atoms and stroke bonds. It does not
  select `material="flat"` or `shading="flat"`.
  `include_boundary_replicas=True` (the default) places each finite molecule
  so its anchor site lies in the home cell, then adds the near-face fragment
  copies described above. A finite molecule inside an extended or mixed cell
  uses that same placement; the extended component stays on its wrapped
  sites. An integer lattice translation of the stored coordinates does not
  change that placement.
  A finite molecule is drawn whole however far it extends. Periodic-component
  rank 0, which is one consistent integer image for every site in the signed
  bond records, makes it finite; its fractional or Cartesian extent never
  decides. A chain whose continuous coordinates cover 1.4 lattice periods
  is drawn as complete copies, and a copy stored with wrapped coordinates is
  unwrapped from those records first, so wrapped and continuous inputs draw
  the same atoms and bonds. Only a bond cycle with a nonzero lattice
  translation (rank above 0) makes a component a network that stays on
  wrapped sites. The extent is only a fallback for a scene without a
  MolCrysKit connectivity report.
  `build_bundle_scene` passes the loader's continuous molecule images as
  `unwrapped_atoms`. A direct `build_scene_from_atoms` call that omits them
  (for `unit_cell` with boundary replicas, and for `asymmetric_unit`) rebuilds
  the same images with `unwrap_from_bond_records` from the signed bond
  records of its MolCrysKit analysis, so a wrapped input draws the same atoms
  and bonds on either entry point. Images passed in are reused and not
  computed again. The helper lives in `mat_viewer.structure.periodic_unwrap`;
  `mat_viewer.loader.periodic_unwrap` re-exports it.
  Library callers that need a strict publication cell can pass
  `include_boundary_replicas=False` to `build_scene_from_atoms` or
  `build_bundle_scene`. Every site is wrapped into the half-open home cell
  `[0, 1)`, including the atoms of a finite molecule that would otherwise
  stay in one piece, and near-face whole-fragment replicas are not emitted. The
  default `include_cross_boundary_bond_endpoints=True` still materializes the
  periodic images required by a MolCrysKit bond that crosses a cell face.
  Those images use `right_image_shift` translated into the wrapped-home
  frame (`S + n_right - n_left`, where `n` is the integer cell folded off
  each stored site). Equivalent coordinates that differ by an integer
  lattice translation therefore share the same atom images, the same bond
  endpoints, and the same molecular connectivity. Every drawn endpoint is a
  displayed atom centre. A pair whose separation is not `BondRecord.distance`
  is omitted rather than minimum-imaged onto an empty point. Ball and
  space-filling renders pass `include_cross_boundary_bond_endpoints=False`
  and keep only the wrapped sites.
  For the first shell of bonded sites across the unit-cell faces, pass
  `one_hop_bond_context=True` with `display_mode="unit_cell"` to
  `build_bundle_scene` or `build_scene_from_atoms`. This explicit option
  starts with each site in the half-open cell and adds the opposite endpoint
  of each signed bond incident on a home site. Duplicate site images are
  drawn once. Fit includes the radii of those exterior neighbours on every
  axis. The selection takes precedence over the boundary replica switches.
  The viewer Display token `wrap_into_cell` (enabled in Unit cell scope) is
  that atoms-only strict cell: it passes `include_boundary_replicas=False`
  and `include_cross_boundary_bond_endpoints=False`. It is display-only.
  Source fractional coordinates, bond identity, and the stored periodic
  shifts on the loaded bundle stay unchanged.
- `asymmetric_unit` — only the asymmetric unit is drawn. It is never
  completed into whole molecules: it shows the symmetry-independent atoms by
  definition, which is half a molecule when the molecule sits on a symmetry
  element. Use `formula_unit` for whole molecules.
- `cluster` — **free molecular cluster mode**. Every MolCrysKit site is
  drawn once at its stored position, where MolCrysKit already keeps each
  molecule contiguous. No formula-unit selection, boundary replica, or
  periodic image is added. Bonds are the MolCrysKit `BondRecord` edges
  whose signed `right_image_shift` joins two drawn sites, so a molecule
  that crosses a cell face keeps its bonds. The 100 Å dummy cells that CIF
  exporters sometimes write around clusters are ignored.

Finite-molecule completion, in one place:

- `unit_cell`, `formula_unit` and display `repeat`: finite (rank-0)
  molecules are always drawn whole.
- Publication crops (`fractional_bounds`, `plane_bounds`): completed when
  `complete_molecules=True` (the default), not completed with `False`.
- `asymmetric_unit`: never completed (a decided contract, see above).
- `cluster` and `slab` keep their MolCrysKit selection and add no
  completion.

Where a drawn finite fragment has a bonded partner that is not drawn, the
boundary resolver reports it in `diagnostics.incomplete_finite_bonds`
(see [periodic boundary of the drawn set](#periodic-boundary-of-the-drawn-set));
it never turns it into a fade.

Both `mat_viewer.scene.build_scene_from_atoms` and `build_scene_from_cif`
accept `show_hydrogen: bool | None = None`. Explicit `False` hides hydrogen
atoms and their incident bonds even when the preset enables them; explicit
`True` shows them. Omission or `None` resolves the structure entry's top-level
`show_hydrogen` first. That key wins over a conflicting
`structures.<name>.style.show_hydrogen`. The merged global and structure
style is used only when the entry omits the key. A fresh Dash scene uses
the same order for the Hydrogens checkbox. When neither sets the key,
hydrogen atoms already present in the input are shown. The
effective boolean is recorded in both `scene["show_hydrogen"]` and
`scene["style"]["show_hydrogen"]`; the supplied preset is not mutated.
This is a display filter, not a change to source atoms or connectivity, and
it does not add hydrogen atoms or coordinates that the input did not contain.
The loaded bundle's first formula-unit scene uses that same omission
resolution. `build_bundle_scene` defaults `show_hydrogen=True`. Explicit
`False` still hides existing hydrogens. On and off results stay in separate
scene-cache entries; the bundle builder does not adopt omission semantics.
Those entries are bounded (8 scenes / 64 MiB for the base map, 6 scenes /
96 MiB after transforms). See `docs/redesign/caches.md`.

`build_scene_from_atoms(..., include_minor=False)` and
`build_bundle_scene(..., include_minor=False)` omit occupancy-minor disorder
alternatives and every bond incident to them. The default is `True`, preserving
the diagnostic view of both alternatives. Use the major-only option for clean
publication formula units after the loader has assigned disorder groups; it
does not alter the source structure or MolCrysKit connectivity.

**Entry-point parity.** `build_scene_from_cif` is a compatibility adapter. It
calls `build_loaded_crystal` and then `build_bundle_scene`, the same path as
`agent.load_structure` followed by `prepare_render`. It forwards
`include_boundary_replicas`, `include_cross_boundary_bond_endpoints` and
`include_minor` to `build_bundle_scene`, and `bond_scale` and
`bond_thresholds` to the loader. The defaults are those of
`build_bundle_scene`. With the same display mode, policies and `RenderSpec`,
`prepare_render` on that scene and on `load_structure(path)` draws the same
sites, the same MolCrysKit bonds with the same signed `right_image_shift`,
and the same atom and bond opacity for loader-confirmed disorder.

A prebuilt scene keeps the policies it was built with. `prepare_render`
rejects a different display mode. It does not rebuild the scene for another
`ViewSpec.include_boundary_replicas`, for a sphere-only representation (a
bundle drops cross-boundary bond endpoint images for those), or for
`show_hydrogen=True` after the scene hid hydrogens. Pass the `StructureInput`
or bundle when these settings change per render, or build the scene with
matching arguments. `build_scene_from_atoms` trusts the disorder flags on the
atoms it receives (`_is_minor`, `is_disordered`). Pass a bundle's `raw_atoms`
with its `molcrys_analysis` to keep the loader's disorder provenance and bond
records.

**CIF input notes.** The `_asym_index` column
(`_atom_site.label_asym_id` mapped to a 0-based index) may be `None` in CIF
inputs that lack `_atom_site_symmetry_multiplicity` or related fields. When
`_asym_index` is absent, the loader bridge falls back to using the stable
row-order index of each site as its asymmetric-unit identifier.

### `mat_viewer.render.assembly.build_scene_from_atoms(atoms, *, style=None, ...)`

ASE `Atoms` → scene dict. Accepts the same `display_mode` values. When
`style["element_colors"]` is provided, the element palette is applied
automatically.

Programmatic builders also accept `bond_scale=` as one positive global
MolCrysKit coefficient. It multiplies calibrated element-class bonding cutoffs:
values below `1.0` tighten connectivity and values above `1.0` loosen it. Pass
the same value to source loading/molecule analysis and scene construction so
PBC unwrapping and visible bonds cannot disagree. `bond_radius` and
`scatter_bond_scale` affect appearance only, not connectivity.

For ORTEP figures, `ortep_adp_mode="crystallographic"` draws the measured ADP
at the requested probability. With neither `ortep_adp_mode` nor
`ortep_hydrogen_radius` set, H/D are drawn as plain 0.15 Å display spheres
(`fixed_hydrogen_radius`) and other atoms are limited by visual caps, not by
changing the stored ADP. `visual_clamped` applies the visual caps to H/D
ellipsoid symbols as well. An explicit `ortep_hydrogen_radius` sets the
fixed H/D display radius. See the [ORTEP rendering contract](ortep_api.md).

For uniformly compressed or expanded structures, try and validate one global
`bond_scale` first. Use `bond_thresholds=` only when no global coefficient can
retain all intended bonds while excluding compressed intermolecular contacts.
Explicit pair thresholds are also multiplied by `bond_scale`; they are not an
independent post-processing filter.

This is the caller-facing contract for issue #58: use `bond_scale` for a
global tolerance change and `bond_thresholds` for element-pair cutoffs. The
same policy is accepted by `build_loaded_crystal`, `load_structure_input`,
cube/ASE adapters, and the terminal/general renderer CLIs (`--bond-scale`
plus repeatable `--bond-threshold ELEMENT1,ELEMENT2=CUTOFF`). The numeric
batch renderer does not implement chemistry thresholds and rejects
`--bond-threshold` when explicitly selected (and auto selection falls back to
the general renderer), so a threshold is never silently ignored. The REST equivalent
is the `mck_overrides` object on `PATCH /api/v2/config`; policy changes rebuild
all populated catalog, uploaded, and direct bundles so a threshold cannot silently remain cached.

The REST config uses TOML-safe structured records for pair thresholds:
`{"mck_overrides": {"bond_scale": 0.9, "bond_thresholds": [{"elements": ["Zn", "N"], "cutoff": 2.5}]}}`.
Updating this policy invalidates bundle and figure caches; populated bundles are
rebuilt with the new MolCrysKit policy.

`mat_viewer.scene.build_scene_from_atoms` remains available as a
compatibility import, but new code should treat scene assembly as part
of the render pipeline. The `scene/` namespace is reserved for per-tab
state and scene-store helpers.

## Style helpers

### Cartesian scale in Plotly views

The main figure, row-figure, skeleton and camera-patch paths derive manual
`aspectratio` from their final Cartesian axis-range spans, in every display mode.
Each ratio component is the corresponding span divided by the largest span, so
one data unit has the same scale along x, y and z. This includes padding and
caller-supplied viewports: using automatic `data` aspect with independently padded
ranges can flatten planar molecular meshes. Atom coordinates, mesh vertices,
viewport endpoints and explicit cameras are not changed to compensate.

The compass uses the same range/aspect normalization. For comparable output
panels, also keep pixel dimensions, projection and camera conventions consistent;
isometric axes alone do not establish a shared scale between separate panels.

### `mat_viewer.renderer.resolve_viewport(scene, style, topology_data=None)`

Resolve one immutable `ViewportSpec` for callers that need to inspect or reuse
the Plotly framing before building a figure. The spec exposes `ranges`,
`aspectmode`, `aspectratio`, and `cube_scale` (data-units per rendered cube
unit), plus a hashable `signature` for camera compatibility and cache keys.
Pass the spec to `mat_viewer.render.viewport.figure_axis_layout(...,
viewport=spec)` when constructing a custom layout so the main scene and compass
consume one scale calculation. Existing `build_figure` and `build_row_figure`
calls resolve this contract internally.

### `mat_viewer.scene.apply_element_colors(scene, element_colors, element_colors_light)`

Re-skin element palettes on a finished scene. Mutates `scene` in place
and returns the same object for chaining; never returns a fresh scene.
Also invoked automatically by `build_scene_from_atoms` when
`style["element_colors"]` is provided.

When `scene["style"]["monochrome"]` is true the function forces every
atom and bond colour to pure black regardless of what `element_colors`
the caller passes, mirroring the rest of the monochrome rendering
pipeline. Callers that want a coloured skin must therefore turn
monochrome off before calling.
Never mutate the module-level `ELEMENT_COLORS` dict — pass kwargs
instead.

### `mat_viewer.renderer.uniform_viewport(scenes, *, padding=0.0)`

Stamp a shared world-cube `viewport` on a list of scenes so every
subsequent `build_figure` call renders at an identical physical length
scale. The cube is the radius-aware bounding cube of the largest input
scene. Use this for N-up grid figures where each panel must depict the
same length per pixel.

### `mat_viewer.renderer.uniform_camera(plans, *, direction=None, up=None, padding=0.0)`

Return one orthographic `CameraSpec` per backend-neutral render plan. The
cameras retain their own fitted centres and depth ranges while sharing a
camera direction and the largest fitted `ortho_scale`, plus optional
world-space padding. Use this before CPU or Matplotlib rendering when N-up
panels must depict the same length per pixel without a Plotly/Kaleido path.

### `mat_viewer.renderer.build_publication_figure(...)`

This is a legacy private compositor retained for the browser application's
internal compatibility surface. The agent-facing CLI does not expose it:
legacy `--publication-*`, `--title`, and `--subtitle` flags fail explicitly.
Agents render one verified CPU SVG/PDF/PNG per view and compose panels in a
separate authorized document or graphics step. Do not call this builder to
bypass that boundary.

For `level="atom"`, each specification is tiled over every unique visible
`(raw source atom, periodic image)` matching `center_species`. The main panel
therefore shows the complete coordination-polyhedron packing represented by the
selected display mode, while the lower row keeps one representative shell per
specification. Molecule-level specifications retain fragment-centred tiling.

Polyhedron paint is independent from the atom `material` and from which tile is
the analysis anchor. Each repeated `--polyhedron` JSON object may set `opacity`,
`edge_opacity`, `edge_width`, and `flatshading`; every periodic equivalent and
its representative panel inherit the same values. Defaults are `0.55`, `0.90`,
`3.0`, and `true`, respectively.

## `build_figure` style keys

Beyond the Dash-driven defaults, `mat_viewer.renderer.build_figure`
honours:

- `material` — `mesh` for real Mesh3d atoms/bonds, or `flat` for
  billboard-style traces.
- `style` — `ball`, `ball_stick`, `space_filling`, `stick`, `ortep`,
  `wireframe`, `vdw`, or `flat_illustration`. Sphere sizes follow the
  [atom radius policy](#atom-radius-policy). `flat_illustration` does not
  set `material` to `flat`.
- `scatter_atom_scale` — multiplier for fixed-pixel atom markers in the
  explicitly selected fast Scatter3d mode (default `0.45`).
- `min_atom_radius` — optional element-agnostic floor in Å for every drawn
  atom sphere. When omitted, the floor is `bond_radius`. (Before the van der
  Waals radius rule it was an H/D-only floor defaulting to
  `1.5 * bond_radius`.)
- `scatter_bond_scale` — multiplier for fast Scatter3d bond-line width
  (default `1.0`).
- `scatter_bond_contrast_color` — optional replacement for a fast bond half
  whose colour has insufficient luminance contrast with the background.
- `disorder` — `opacity`, `dashed_bonds`, `outline_rings`,
  `color_shift`, or `none`. Occupancy-driven opacity is now applied by
  default to **all** loader-confirmed disordered atoms (not only
  unresolved sites): each disordered atom's alpha is proportional to its
  crystallographic occupancy. Set `disorder="none"` to opt out and render
  disordered atoms fully opaque. This is independent from `material` and
  `style`.
- Legacy aliases: `fast_rendering=True` maps to `material="flat"`;
  `minor_wireframe=True` maps to `disorder="outline_rings"`; and
  `minor_opacity` only applies to a minor record that carries no
  occupancy, and only when `disorder="opacity"`.
- Explicit `fast_rendering=True` preserves every manifested scene bond and draws
  its endpoint-coloured bond halves after the fixed-pixel atom markers. This
  ordering keeps short N-H/O-H bonds visible in fitted unit-cell overviews;
  Mesh3d retains depth-correct bond-before-atom ordering.
- `show_title` — set to `False` to suppress the Plotly panel title
  when the caller composes panels externally (e.g. with Matplotlib
  subplot titles or `make_subplots`).
- `axes_labels` — list of three strings substituted for the default
  `["a", "b", "c"]` legend on the axis triad. Clusters typically set
  `["x", "y", "z"]`.
- `element_colors`, `element_colors_light` — per-element hex overrides
  layered on top of the vendored palette. Equivalent to calling
  `apply_element_colors` with the same dicts.
- `projection` — `"perspective"` (default) or `"orthographic"`. Use
  orthographic projection for crystallographic panels where depth
  foreshortening should not change apparent bond lengths.
- `camera_eye_distance` — Plotly camera eye distance multiplier
  (default `1.8`). Larger values reduce perspective depth when
  `projection="perspective"`; orthographic views keep the same visual
  scale but still use the eye direction.
- `ortho_scale` — explicit half-height of the orthographic viewing
  volume in world (Å) units. When set, overrides the auto-fitted scale
  derived from visible atom bounds. Useful for locking panel sizes
  across a figure grid.
- `camera_fit` — style/API name for a fit strategy. It is not a
  `mat-vis render` flag. `"cell_and_visible_atoms"` (default when cells
  are drawn on a structure with no isosurface) fits cell corners and
  visible atoms. `"visible_atoms"` fits atomistic content and ignores
  cell geometry. A shown cube isosurface is framed on atom spheres plus
  mesh vertices regardless of this field; the grid and cell box do not
  own that viewport.

### Interactive scale and repeated molecular packing

`build_figure` and `build_row_figure` keep the requested mesh material by
default, including scenes above 2,000 atoms. Sphere radii and bond cylinder
radii are world lengths in Å and zoom with the coordinates. Passing
`force_quality=False` opts into the atom-count fallback. Explicit flat or
fast styles retain their screen-space markers.

`atom_groups`, `style_overrides`, and `entity_defaults` use that same
quality choice for every atom partition. A partition does not switch to
screen-space markers from its own atom count. An explicit flat material
or `fast_rendering` flag on a partition still selects screen-space atom
markers. A repeated scene keeps its own mesh and label trace caches. A
mesh above the per-scene byte budget is drawn for that request and left
out of the cache, so the next identical request builds it again.

A display repeat translates each rank-zero molecular fragment as a whole
from its unit-cell placement, including fragments that extend more than one
lattice period. Chains, layers, frameworks and explicitly wrapped unit cells
remain lattice-site repeats. A repeated block is closed the way the single
cell is: when the repeated scene drew closing copies of extended sites
(boundary replicas or framework context), the block draws those copies at
every block offset and keeps the ones whose `(site, image)` node is not
already drawn, so sites at fractional 0 also appear on the far faces, edges
and corners of the `na x nb x nc` block and no interior site is doubled. A
strict cell (`include_boundary_replicas=False`) stays strict. Display copies
retain their source site and replica offset. The deposited structure and
cell population stay unchanged.

### Interactive style overrides

`PATCH /api/v2/style_overrides` accepts the same renderer-safe colour subset
for `color` and `edge_color`: `#rgb`, `#rgba`, `#rrggbb`, `#rrggbbaa`, or one
of the portable basic names `black`, `white`, `red`, `green`, `blue`, `gray`,
`grey`, `yellow`, `orange`, and `purple`. CSS functions (`rgb(...)`,
`rgba(...)`, `hsl(...)`) and bare hexadecimal strings are rejected with HTTP
400 rather than being deferred to Plotly's renderer. Persisted state is
normalised with the same rules, so a malformed legacy override is ignored
without taking down a render callback.

The endpoint also accepts `targets: [{"id": "...", "kind": "..."}, ...]`
with one `style` object. The server computes the common supported fields and
applies the patch to every target only when the full patch is valid; use
`reset: true` with the same list to clear each target. `property_color` is a
valid atom field and can be reset independently of `color`.

Style resolution is field-wise. The resolver applies renderer defaults, then
the selected theme, kind defaults, matching rules, parent/scope overrides, and
the exact instance override; a child override therefore changes only the
fields it supplies and cannot repaint a sibling. Generic geometry (`mesh`),
coordination polyhedra, and BFDH facets have stable defaults even when a scene
payload omits a paint field. `theme="dark"`/`"light"` may be supplied by
library callers, or a mapping can provide exact theme colours.

For a multi-selection, use
`mat_viewer.render.style.resolver.style_fields_for_targets(...)` to obtain the
intersection of fields supported by every selected kind. Applying a patch with
`merge_style_overrides_for_targets(...)` rejects fields outside that
intersection atomically. Atom `property_color` is independent from the solid
`color` override, so removing that field restores the active continuous
property map on the next scene rebuild.

Anchored scientific arrows are supplied with `vector_overlays=` or
`scene["vector_overlays"]`; see [vector overlays](vector_overlays_api.md).
They are world-space Mesh3d content and therefore differ from corner compass
annotations.

### CPU frame overlays

`mat_viewer.render.cpu.composite_primitives(rgba, depth, camera, primitives)`
composites backend-neutral render primitives over an existing CPU-rendered
frame. `rgba` is an `(height, width, 4)` array and `depth` is an
`(height, width)` array; both must use the same viewport dimensions and
`CameraSpec`. Depth values are positive camera-space distances (`-z`), not
normalized device depth. The function assumes the supplied color and depth
buffers were produced with that camera; it cannot verify that correspondence.

The input arrays are not mutated; the function returns fresh arrays, with
`uint8` RGBA and a depth buffer copied from the input and updated by the
nearest accepted opaque hit. Pixels without an opaque write retain their input
depth. Transparent primitives, text, and metadata overlays affect color but do
not write depth. Opaque lines with `depth_test=False` write `-inf` at covered
pixels to remain in front of later depth tests.

### Native analytic overlay metadata

Entries in `scene["isosurfaces"]` may carry a `metadata` mapping in addition
to `vertices`, `triangles`, `normals`, `color`, and `opacity`.  The mapping is
preserved by the backend-neutral overlay adapter, so a renderer can opt into
an analytic path without changing the public mesh schema.  Cube isosurface
meshes store the shared shading record at `metadata["material"]`.
`opacity` is the object alpha. The coefficient mapping copied to
`metadata["surface_material"]` omits `opacity` and `light_scale`. The CPU
surface shader evaluates that mapping, including Fresnel. See
[Isosurface material](cube_api.md#isosurface-material). The CPU renderer
currently recognises the following optional sphere keys:

- `_raster_shape="sphere"`, `_raster_center`, and `_raster_radius` select the
  exact world-space sphere silhouette;
- `_raster_light`, `_raster_ambient`, `_raster_diffuse`, and
  `_raster_two_sided` control its deterministic directional shading; the
  light vector is camera-space, ambient plus diffuse weights are normalised
  when their sum exceeds one, and `two_sided` changes lighting only rather
  than culling fragments;
- `_raster_specular` and `_raster_shininess` add an optional camera-space
  highlight;
- `_raster_alpha_front_factor` and `_raster_alpha_back_factor` scale the
  primitive opacity across the visible sphere. This optional per-pixel alpha
  path is more expensive than the ordinary opaque sphere path.

These keys are deliberately namespaced as renderer metadata.  They do not
replace the mesh vertices or alter scientific coordinates, and backends that
do not implement the analytic path can render the supplied mesh normally.
An atom or bond with an explicit `_render_opacity_scale=0` is treated as
hidden geometry, keeping opacity-based local-environment reveals from leaving
black fragments in transparent exports.

## Static exports and interaction traces

`build_figure(..., include_interaction_traces=False)` and
`build_row_figure(..., include_interaction_traces=False)` omit transparent
atom/bond/polyhedron picking markers and the empty disorder-preview overlay.
Use this for Kaleido/publication exports. The default remains `True` for the
interactive Dash viewer, where these traces provide hover and right-click hit
targets.

Mesh face target maps (`face_ids`, `face_ordinals`, and `vertex_face_ids`) are
also interaction metadata. They are included when interaction traces are
enabled so a browser hit can resolve a stable facet/polyhedron ID, and omitted
from static figure payloads by default. Callers that assemble geometry traces
directly can opt in with `geometry_entity_traces(..., include_face_ids=True)`.
This keeps publication JSON/SVG payloads free of transient browser target
state while preserving exact IDs for interactive picking.

Atom instance IDs are scoped as `source` plus either a periodic `image` or an
explicit `symmetry` operation. A symmetry transform therefore cannot collide
with a real boundary replica that happens to use the same integer tuple. The
source token remains stable when display order, hydrogen visibility, or scope
changes reorder the manifested atom list.

Picking markers explicitly disable their Plotly marker outlines. Relying on a
transparent marker fill alone is unsafe because Plotly may resolve a white
bubble-marker outline, which becomes a visible WebGL artifact in static export.
- `camera` — explicit Plotly camera mapping. The CLI exposes this as
  `--camera-axis`, `--view-direction`, `--camera-position`, and
  `--camera-up`. Static CLI renders default to a `+c` lattice-axis view with
  orthographic projection. Programmatic callers may pass `eye` / `center` /
  `up`, or the legacy `position` / `focal_point` / `up` form.

## Arbitrary 3-D geometry entities

Programmatic callers may attach any Cartesian mesh to
`scene["geometry_entities"]`.  The renderer sends each entity as a real
Plotly `Mesh3d` trace, so opaque faces share the WebGL depth buffer with atoms,
bonds, BFDH morphology, and coordination polyhedra.  Their vertices are also
included in the viewport calculation, preventing an oblique object from being
clipped at the panel edge.

Use the convenience builders exported from `mat_viewer.renderer`:

```python
from mat_viewer.renderer import build_figure, through_cylinder_entity

scene["geometry_entities"] = [
    through_cylinder_entity(
        lattice=scene["M"],
        direction_hkl=[1, 0, 0],
        radius=10.0,
        center_frac=[0.5, 0.5, 0.5],
        caps=False,                 # open through-channel
        segments=48,
        name="through-cylinder",
        entity_id="void-100",
        color="#4F7CFF",
        opacity=1.0,
        show_edges=True,
    ),
]
fig = build_figure(scene, {"material": "mesh", "projection": "orthographic"})
```

For non-cylindrical objects, `mesh_entity(vertices, faces, ...)` accepts
`N×3` Cartesian vertices and triangular or polygonal index faces.  Polygon
faces are triangulated without changing their winding, so callers should use
consistent outward-facing order when lighting matters.  `opacity=1.0` is the
reliable mode for exact per-pixel occlusion; transparent WebGL surfaces are
subject to Plotly's trace-level alpha compositing; atom/bond traces made
partially transparent by disorder settings have the same limitation.
`show_edges=True` adds
depth-aware 3-D line segments, useful for open channels or translucent
surfaces.  For a hand-built polygon mesh, pass an explicit `edges=` list if
you want to suppress triangulation diagonals; the cylinder builder supplies
clean ring/axis edges automatically.  Geometry entities are currently part of the Plotly 3-D path;
the intentionally 2-D `flat + ortep` publication renderer rejects them instead
of silently dropping their depth.  Likewise, `build_figure` requires
`material="mesh"` whenever entities are present.  For such scenes the
automatic large-scene scatter fallback is disabled, so an opaque entity and
the atom meshes remain in the same depth-tested pipeline; callers can still
opt into `fast_rendering=True` when approximate billboard output is preferred.
When the axis is already known in Cartesian coordinates, use
`cylinder_entity(center, axis, radius, length, ...)` directly; the
`through_cylinder_entity` wrapper above is the lattice/HKL-safe variant.

### Implicit surfaces

Use `implicit_entity(field, bounds, ...)` when the geometry is naturally
defined by a scalar field rather than by hand-written vertices. The sampler
accepts a vectorised `field(points)` callable (preferred), a broadcastable
`field(x, y, z)` callable, or a scalar xyz callable. `bounds` is always
required because a plane or another unbounded field needs a finite clipping
domain:

```python
from mat_viewer.renderer import implicit_entity

sphere = implicit_entity(
    lambda points: (points**2).sum(axis=1) - 25.0,
    ((-6.0, 6.0), (-6.0, 6.0), (-6.0, 6.0)),
    resolution=36,
    name="sphere",
    color="#4F7CFF",
)
plane = implicit_entity(
    lambda x, y, z: z - 1.0,
    ((-6.0, 6.0), (-6.0, 6.0), (-6.0, 6.0)),
    resolution=24,
    name="plane",
    color="#F28E2B",
)
scene["geometry_entities"] = [sphere, plane]
```

The field is sampled immediately with marching cubes (and a dependency-free
marching-tetrahedra fallback), then stored only as a validated Cartesian mesh;
callables are not retained in scene JSON. Consequently planes, spheres,
implicit cylinders, signed-distance fields, and project-specific surfaces all
share the same renderer and depth buffer. Vectorized or broadcast callables
are preferred for large grids; the scalar `field(x, y, z)` compatibility form
executes once per sample and can be substantially slower. Increase
`resolution` for curved surfaces, and keep opaque geometry at `opacity=1.0`
when exact occlusion is important.

## Worked example

See `scripts/04_static_publication.py` for an end-to-end recipe that
combines `build_scene_from_cif` + `uniform_viewport` + `build_figure` +
`export_static` into a publication PDF.

## Interactive scene-state persistence

The Dash service treats `ViewerBackend.record_state()` and
`patch_state()` as fire-and-forget memory updates. They update the
active per-tab `Scene` immediately, mark the `SceneStore` dirty, and
return without writing `.local/crystal_view_scenes.json` on the request
thread. A background debounce worker performs the disk save, and
explicit preset/export flows flush before producing their artifacts.

For UI/browser mutations, prefer `/api/v2/intent` or
`ViewerBackend.apply_intent()` over writing multiple Dash stores
directly; the reducer gives each client an ordered mutation stream and
keeps tab, camera, and style edits from racing one another.


## Mercury stored-site input

The unified loader APIs accept `.mryx` via MolCrysKit IO, with each stored
structure treated as a document-index frame, not a simulation-time sample.
`iter_atomistic_frames` yields those frames in document order, but the read is
eager: MolCrysKit materializes the whole document before the first yield.
`build_loaded_crystal` accepts the same suffix but
selects only the first structure. Source labels, raw metadata and import
diagnostics remain on the bundle. This does not expand symmetry or
restore Mercury UI state; see [MRYX contract](../mryx.md).

## Atom radius policy

One element table and one rule size every drawn atom sphere, in every
pipeline: RenderPlan (CPU raster/vector, Matplotlib, GPU, the Plotly plan
adapter), the legacy `build_figure` traces and Dash camera fit, the array
batch kernel (`fast_cli`, GPU frame batches), the ORTEP missing-ADP
placeholder, isosurface framing, and the standalone WebGL viewer (which
receives each atom's drawn radius and the bond radius from
`viewport_model`). The rule lives in `mat_viewer.render.radius`.

- **Reference radius.** `mat_viewer.config.atom_radius(symbol)` returns
  MolCrysKit's van der Waals radius (Bondi for the usual organic elements;
  H 1.20, C 1.70 Å). `D`/`T` use hydrogen's value. Elements the table lacks
  (heavy actinides and beyond) use `UNTABULATED_REFERENCE_RADIUS_A` = 2.0 Å.
  A user-config `colors.atom_radius` entry replaces the value for the
  elements it names. A scene atom's `atom_radius` stores its reference
  radius; a per-atom style override `radius` replaces it for that atom.
- **Representation scale.** drawn = `scale × reference × atom_scale`, with
  `BALL_STICK_REFERENCE_SCALE` 0.20 (`ball_stick`, `flat_illustration`, the
  ORTEP placeholder), `BALL_REFERENCE_SCALE` 0.35 (`ball`: the largest round
  fraction at which bonded spheres of common covalent bonds do not
  intersect), and `SPACE_FILLING_REFERENCE_SCALE` 1.0 (`space_filling` and
  `vdw`: the full van der Waals sphere). `stick` and `wireframe` draw every
  atom at `bond_radius`.
- **Floor.** The only floor is element-agnostic: `bond_radius`, so no atom
  is thinner than its bonds. `min_atom_radius`, when set, replaces it for
  every element. There is no hydrogen-only factor and no coordination-only
  factor: within a representation the drawn radius is monotone in the
  reference radius, so hydrogen is never drawn larger than a heavier atom,
  and ionic, coordination, and molecular structures use the same rule.

Drawn radii at the defaults (`atom_scale` 1.0, `bond_radius` 0.15 Å):

| representation | H | C | N | O | S | Cl | Na | Fe | Pb | I |
|---|---|---|---|---|---|---|---|---|---|---|
| reference | 1.20 | 1.70 | 1.55 | 1.52 | 1.80 | 1.75 | 2.27 | 2.04 | 2.02 | 1.98 |
| `ball_stick` | 0.240 | 0.340 | 0.310 | 0.304 | 0.360 | 0.350 | 0.454 | 0.408 | 0.404 | 0.396 |
| `ball` | 0.420 | 0.595 | 0.542 | 0.532 | 0.630 | 0.612 | 0.794 | 0.714 | 0.707 | 0.693 |
| `space_filling`, `vdw` | 1.200 | 1.700 | 1.550 | 1.520 | 1.800 | 1.750 | 2.270 | 2.040 | 2.020 | 1.980 |
| `stick`, `wireframe` | 0.150 | 0.150 | 0.150 | 0.150 | 0.150 | 0.150 | 0.150 | 0.150 | 0.150 | 0.150 |

Before this rule, `ball_stick` drew 0.46 × a compact display table with a
0.16 Å floor in RenderPlan (every heavy atom 0.16 Å, H 0.225 Å from a
1.5 × bond H/D floor, coordination endpoints 2 × bond) while the legacy
traces drew the same stored value at 1.0×; `ball` and `space_filling`
were the same compact spheres. A preset that sets none of `atom_scale`,
`min_atom_radius`, or radius overrides now shows larger, element-ordered
ball-and-stick atoms and van der Waals `space_filling` spheres. Presets
that set these keys keep their meaning, except that `min_atom_radius` now
applies to every element.

