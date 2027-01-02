# CLI Reference

Atomaestro renders atomistic structures and trajectories without launching the
browser viewer. Every input format is parsed into the same canonical structure
frame before scene construction. The command remains `mat-vis`. The
published renamed release is `atomaestro` 0.0.7. The predecessor is
`matter-vis` 0.0.6. Optional extras in this checkout use
`python -m pip install -e ".[web]"` and the same extra names on PyPI,
for example `python -m pip install "atomaestro[web]"`. There is no second
command. An existing `matter-vis` install is moved by uninstalling it, or
by using a new environment, and then installing `atomaestro`. See
[the migration guide](rebranding.md).

## Quick start

~~~bash
# Inspect and preflight without writing a file
mat-vis inspect structure.cif --json
mat-vis inspect trajectory.extxyz --properties --json
mat-vis render structure.cif -o figure.png --backend cpu --check --json

# Static CIF through the base CPU renderer
mat-vis render structure.cif -o figure.png --backend cpu --json

# VASP structure
mat-vis render POSCAR -o figure.png --view unit_cell

# One frame from an ASE trajectory
mat-vis render trajectory.traj --frame 20 -o frame.png

# LAMMPS trajectory with explicit atom-type order
mat-vis render run.dump --type-map O H -o trajectory.gif \
  --frame-range 0:100:2 --fps 12 \
  --display-time ps --time-step 0.5 --time-step-unit fs

# NEB/path animation with progress and an independently derived observable
mat-vis render neb.extxyz -o neb.gif --fps 6 \
  --frame-field 'lambda=metadata:lambda,role=progress' \
  --frame-field 'angle=metadata:rotation_deg,role=observable,unit=deg' \
  --frame-label 'lambda={lambda:.2f}  rotation={angle:.1f} deg'

# Interactive HTML
mat-vis render structure.extxyz -o interactive.html --backend plotly --orthogonal

# Discover the bundled Agent Skills without cloning the repository
mat-vis skills list --json
mat-vis skills show visualize-materials
mat-vis skills show visualize-materials --file references/camera.md
mat-vis skills tree visualize-materials
mat-vis skills show visualize-materials --all
~~~

## Mercury MRYX

`mat-vis render document.mryx --frame 1 -o stored-sites.png --backend cpu`
uses the shared MolCrysKit reader. Each stored structure is one selectable frame.
This is stored-site import, not symmetry expansion or Mercury session restoration.
`--frame` selects a document index. `--display-time` is not inferred from that
index; it requires `time_fs`, `time_ps`, or `time_ns` on every selected frame.
See [MRYX entry points, dependency and limitations](mryx.md).

## Subcommands

| Command | Description |
|---------|-------------|
| inspect | Report bounded source and structure metadata as JSON |
| capabilities | Resolve requested features to exact optional extras |
| skills | Discover and read bundled Agent Skills progressively |
| render | Render a structure, one trajectory frame, or a GIF/MP4 animation |
| board | Write many structures to one interactive HTML page |
| serve | Launch the interactive Dash browser viewer |
| tui | Open a supported structure or trajectory frame in the terminal |
| operate | Commit a structural operation. `operate build-supercell` builds a new lattice. There is no `operate supercell` alias. Display repeats stay on `tui --repeat` and `POST /api/v2/state` `supercell`. |

### science — scientific reports and artifacts

`mat-vis science apply_chemical_edit parent.cif --target replacement.cif --params-file edit.json -o frozen.zip`
writes the mapped CF0 or its refusal evidence. Use `structure_inventory` to
resolve stable molecule and site selectors. Parameters and measured comparison
outputs are documented in [Frozen geometry edits and packing transfer](agents/scientific_counterfactual.md).

`mat-vis science list` prints one line for each scientific capability, and
`mat-vis science describe NAME` prints its parameter and result schema. `science
list --json` prints every schema at once, about 400 kB. Complete reports repeat
each site and can exceed 1 MB. `--brief` prints a bounded view in which every
shortened part names its path, `--select PATH` prints the part at a path such
as `data.contacts.0` or `data.contacts.*.id`, and `--report FILE` writes the
complete JSON. `operate` accepts `--brief` and `--select` as well. For example, `mat-vis science composition sample.cif -o composition.zip`
writes a manifest with the source fingerprint, cell and species counts. Pass
`--target other.cif` for a two-input capability and `--params-file params.json`
for structured parameters. Pass `--repository DIRECTORY` on each call to retain
artifacts across CLI processes. For example, run `science disorder_candidates`
with that directory, then use the returned `artifact_id` as
`ensemble_artifact_id` and chosen realization IDs in the next
`assemble_replica_supercell` request. The frozen archive supplies its generation
recipe and effective seed. A terminal viewer accepts `:science list` and
`:science composition -o composition.zip` against its active structure.

Scientific reports include `chemistry`, `validate`, `validate_against`,
`interactions` and `polyhedron_network`. See the [scientific analysis
examples and parameter guide](agents/scientific_analysis.md).

The `science` command also runs revision-preserving construction. Use
`mat-vis science surface_terminations structure.cif --params-file surfaces.json -o slabs.zip`
to export a set of Miller terminations with their integrity reports.
Shape, vacancy, cell, molecule and replica-supercell recipes use the same
command. See the [construction reference](agents/scientific_construction.md).

`mat-vis science interpolate_crystal start.cif --target end.cif -o path.zip`
exports a mapped sequence of P1 frames and a multi-frame ExtXYZ trajectory.
For variable cells, internal coordinates, symmetry operations and explicit
reaction groups, see [geometric paths](agents/scientific_paths.md).

Build a native periodic chain with `mat-vis science build_periodic_chains
--params-file request.json -o chain.zip`. Read a matching structure/graph
pair with `mat-vis science inspect_periodic_bundle structure.cif --sidecar
structure.json -o checked.zip`. See the [symmetry and periodic construction
examples](agents/scientific_construction_models.md) for true-ASU and P1 exports,
statistical companions and explicit realization selection.

Use `mat-vis science scientific_io input.cif --params-json '{"format":"extxyz"}'`
to preflight an actual round trip. Add `"mode":"export"` to produce a projection
with a native input companion. See the [scientific I/O matrix](agents/scientific_io.md).

### operate — structural commits

```bash
mat-vis operate build-supercell structure.cif --a 2 --b 3 --c 1 -o supercell.cif --json
```

`build-supercell` requires three positive integers. A nondiagonal matrix is
rejected. `--preview` builds a candidate and does not write a new revision.
Other commands take `--params-json`: `build-slab`, `insert-molecule`,
`delete-sites`, `replace-species`, `translate-atom`, `translate-molecule`,
`rotate-molecule`, `rotate-fragment`, `reperceive-bonds`, `add-hydrogens`,
`remove-solvent`, `materialize-selection`, and `commit-disorder-candidate`.
`rotate-molecule` takes `sites`, a 3-vector `axis`, and `angle` in degrees.
`rotate-fragment` takes two ordered `sites` and `angle`; it does not take
`axis`. `operate supercell` is not a command.

List disorder candidates and use the returned `realization_id` to reproduce
and commit one realization in a fresh offline session.

```bash
mat-vis operate disorder-candidates input.cif --method enumerate --count 4 --json
mat-vis operate disorder-candidates input.cif --method enumerate --count 4 \
  --select-realization ID_FROM_THE_LIST -o selected.zip --json
```

For random sampling, reuse the preview's effective `seed` when selecting a
realization. `--coupled` and `--independent-assemblies` use the same
MolCrysKit policies as the live service. The archive
contains `structure.cif` and `provenance.json`, including the parent, selected
site identities, scientific fingerprint and SHA-256 of the CIF bytes.
`inspect --json` reports `partial_occupancy_sites` and `confirmed_disorder_sites`
separately. The existing `has_disorder` field includes partial occupancy.

```bash
mat-vis operate rotate-molecule structure.cif \
  --params-json '{"sites":["site-1"],"axis":[0,0,1],"angle":90}' --preview --json
mat-vis operate rotate-fragment structure.cif \
  --params-json '{"sites":["site-2","site-3"],"angle":60,"moving_side":"j"}' --preview --json
mat-vis operate translate-atom structure.cif \
  --params-json '{"sites":["site-1"],"vector":[0.25,0,0]}' --preview --json
mat-vis operate translate-molecule structure.cif \
  --params-json '{"sites":["site-1"],"vector":[0.25,0,0]}' --preview --json
mat-vis operate reperceive-bonds structure.cif \
  --params-json '{"bond_scale":1.0}' --preview --json
```

`inspect`, `capabilities`, and `render --check` are the agent preflight surface.
`--check` resolves requirements only and never creates the output.

### skills — bundled Agent Skills

`mat-vis skills install DIRECTORY` copies every bundled skill into an agent's
skills directory, for example `.claude/skills`. It writes nothing when a skill
folder is already there, unless `--force` is given. `analyze-structure` covers
the `science` command and `operate-structure` covers `operate`.

The other `skills` commands are read-only. They use the installed skill resources, so they
also work from a different current directory after installing a wheel. They do
not import the renderer or optional numeric dependencies. The
default `show` command prints only the raw `SKILL.md` entrypoint. Use
`--file` for one referenced resource, `tree` to inspect local links without
reading their bodies, or `--all` to expand reachable Markdown in deterministic
link order. Scripts and external links are never executed or expanded. Links
inside fenced or inline code are examples, not resources. A closing fence must
be at least as long as its opener, so a shorter fence shown inside the example
stays inside the block. Four-space indented code blocks, and inline spans whose
backtick runs differ in length, are still ordinary text. A link to a directory
is a non-document target. If a default `show` document links to a missing file,
the document is still printed, each broken link is reported on stderr, and the
process exits with status 2. `tree` and `show --all` stop before printing a
partial resource graph. Add `--json` to `list`, `show`, or `tree` for
machine-readable output. Failures that reject the command, including an unknown
skill, write `Error: ...` to stderr and, with `--json`, a
`mattervis.error/v1` object (`schema`, `ok: false`, `error`) to stdout.

## tui — terminal and online agent sessions

To compare local geometry across different supercells, start at six columns
per angstrom (three rows per angstrom in a 2:1 terminal font):

```bash
mat-vis tui structure.cif --repeat 3 3 1 --columns-per-angstrom 6 --label element
```

The optional `--columns-per-angstrom N` flag accepts 0.25 through 32 for
orthographic pictures, including static and JSONL frames. It selects atom
level when the level is auto. The camera target, or `--center` if supplied,
stays in the middle until panned. Larger cells can extend off screen.
Resize to see more or less area. Use `v` to toggle between the fitted overview
and local camera, arrows to pan, and `o` / `u` to zoom. Zoom multiplies the
base density. Use `f` for depth slicing when atoms overlap along the viewing
direction. Return to the overview before switching to perspective.

`mat-vis tui INPUT` opens the existing Textual terminal viewer. Large periodic
cells start at a bounded overview. Discrete molecular crystals use one marker
per manifested molecule and label the species. A large connected fragment, as
in a MOF or polymer, uses a screen-space bonded skeleton so the network remains
visible instead of collapsing to one centroid. Press `L` in the interactive
viewer or pass `--level atom` to inspect atom geometry; `--level molecule`
forces the overview for smaller cells as well. `--level auto` is the default.
`--no-interaction` prints a titled static frame. `--session-format jsonl` instead
keeps one stateful controller alive and accepts caller-selected semantic
actions on stdin:

~~~bash
printf '%s\n' \
  '{"action":"observe"}' \
  '{"action":"orbit","arguments":{"yaw_deg":30,"pitch_deg":15}}' \
  '{"action":"close"}' | \
  mat-vis tui structure.extxyz --session-format jsonl \
    --charset ascii7 --width 100 --height 36
~~~

Every input line receives one JSON response line and stdout is flushed after
each response. Actions are selected online by the caller; Atomaestro does not
pre-plan a trajectory or repair malformed natural-language commands.

JSONL observations are always monochrome and ANSI-free. The default charset is
`unicode`, using Unicode Braille geometry without ANSI colour; pass
`--charset ascii7` when every observation field must also serialize as ASCII
bytes.

`--charset unicode|ascii7` is available for both static and JSONL output.
`ascii7` selects printable ASCII geometry and implies monochrome output;
`unicode` preserves the default Braille renderer. `ascii7` frames are
printable 7-bit ASCII without ANSI escapes. The static status line above a
non-interactive frame can still contain a degree sign; it is not part of the
frame or of a JSONL observation. The Unicode profile may contain
Braille and superscripts; JSONL sessions stay monochrome, while interactive
and static colour Unicode can still contain ANSI from the built-in compositor.

`--renderer ID` and `--renderer-config FILE` select one frame backend for both
static output and `--session-format jsonl`. The default is `mattervis.native-v1`,
and omitting the flags leaves the picture and default JSONL traces unchanged.
A missing id, incompatible API, bad pin, or malformed frame exits with an
error and does not draw the native picture instead. Renderer choice is not a
JSONL action. `--observation-profile model` applies only to JSONL observations
and strips chemistry warnings, formulas, and the source title. See
[the renderer contract](agents/tui_renderer_api.md).

JSONL sessions support
`observe`, `reset`, `orbit`, `align`, `pan`, `zoom`, `fit`, `set_display`,
`select`, `focus`, `clear_selection`, `clear_focus`, and `close`.

The `--format structured` form keeps a compact crystal summary and molecule
overview. For large cells it includes a bounded atom sample and reports how
many rows were omitted; its ASCII art follows the same molecule or framework
overview policy. Use JSONL `select`/`focus` actions for exact local inspection
instead of passing a whole unit-cell atom dump through the terminal.

---

## render — Structure and trajectory export

~~~
mat-vis render INPUT -o OUTPUT [options]
~~~

### Input and output arguments

| Argument | Description |
|----------|-------------|
| INPUT | Atomistic structure or trajectory path |
| -o, --output | Output path; format is inferred from its extension |
| --input-format FORMAT | ASE format name for an ambiguous filename |
| --type-map ELEMENT ... | Complete LAMMPS atom-type order |
| --frame INDEX | Static frame index; negative indices are accepted |

Supported inputs:

| Input | Reader |
|-------|--------|
| CIF | MolCrysKit renderer-ready public records |
| Cube | Cube parser and volumetric isosurfaces (`[cube]`) |
| POSCAR, CONTCAR, .vasp | ASE VASP reader |
| XYZ, extxyz | ASE, including multi-frame files |
| .traj | ASE trajectory reader |
| LAMMPS dump, lammpstrj | ASE LAMMPS text-dump reader |
| LAMMPS data/configuration | ASE LAMMPS data reader |
| Other ASE-readable files | ASE auto-detection or --input-format |

When an ASE frame supplies a non-negative integer `molecule_index` for every
atom, MolCrysKit perceives bonds and periodic images within each source group;
nearby atoms from different groups are not merged into a larger molecule.
Disconnected atoms within a group may still become separate components. IDs
need not be contiguous and the original per-atom array remains available.
The current MolCrysKit identifier has no partition argument. The loader
passes atoms outside each group as `exclude_indices` and keeps the
indices MolCrysKit returns. It slices a group only for an identifier
that accepts neither `exclude_indices` nor a partition array, and then
rewrites only the partition-local endpoint indices.
Without that array, the usual whole-frame bond perception is unchanged. The
`--bond-scale` and `--bond-threshold` options apply within each group.

LAMMPS numeric types are not elements. Pass --type-map whenever the source does
not encode element identity unambiguously; the order is type 1, type 2, and so
on. Atomaestro never guesses it from a model filename.

### Per-atom property colors

Discover fields before selecting one:

~~~bash
mat-vis inspect INPUT --properties --json
mat-vis inspect INPUT --property-data properties.json --properties --json
~~~

Fields are qualified as `array:NAME`, `column:NAME`, or `sidecar:NAME`.
Unqualified names are accepted only when unique. Discovery reports source,
dtype, trailing shape, components, and unit; LAMMPS discovery reads the indexed
`ITEM: ATOMS` header without parsing atom rows.

| Flag | Default | Description |
|------|---------|-------------|
| `--property-data MANIFEST` | — | `mattervis.atom-properties/v1` JSON + relative NPY sidecar |
| `--color-by FIELD [FIELD ...]` | — | Enable continuous atom colors |
| `--color-reduction MODE` | `auto` | `auto`, `scalar`, `magnitude`, `component`, `trace`, `mean_normal`, or `von_mises` |
| `--color-component NAME_OR_INDEX` | — | Component used by `component` reduction |
| `--colormap NAME` | `viridis` | Colormap used to build the shared 256-color LUT |
| `--color-range MIN MAX` | exact selected range | Fixed clipping range; skips the global property prescan |
| `--color-center VALUE` | — | Put this physical reference at the LUT midpoint |
| `--nan-color COLOR` | `#BDBDBD` | Color for NaN/Inf values |
| `--color-label TEXT` | field name | Colorbar label |
| `--color-unit UNIT` | declared unit | Display/provenance only; no conversion |
| `--no-colorbar` | off | Omit the reserved right-side colorbar region |

Scalar fields color directly and a three-component vector uses magnitude under
`auto`. Tensor fields require an explicit reduction; six-component tensors
also require declared component order. Automatic range is the exact finite
minimum/maximum over all selected source atoms and frames, before repeat or
display filtering. Non-finite values use the missing color and are counted; an
all-non-finite selection fails. Explicit atom-group colors override the
property base color. Each bond half inherits its endpoint's final atom color,
so property-colored atoms produce a two-tone bond by default. Override selected
bonds directly with `--bond-group SELECTOR color=#RRGGBB`; for example,
`--bond-group all color=#333333` makes every bond monochrome. See
[`agents/atom_property_coloring.md`](agents/atom_property_coloring.md) for the
sidecar schema, alignment, metadata, and Python/REST APIs.

### Renderer selection

`--renderer auto|batch|general` defaults to `auto`. Every supported input is
first normalised to the same contiguous frame arrays. Auto selection uses the
total atom-frame workload (atoms across all selected frames, after `--repeat`),
so both one large static structure and a long trajectory can select the array
batch renderer. It does not branch on CIF/XYZ/LAMMPS filenames. Labels, axes,
vectors, and other overlays are composed as rendering layers and do not decide
the numeric base renderer. PNG, GIF, and MP4 can all use the batch path.

### Supported output formats

| Extension | Format | Backend |
|-----------|--------|---------|
| .png | Raster image | CPU 3D, Matplotlib projected 2D, explicit Plotly + Kaleido, or native GPU (wgpu) |
| .pdf | Vector PDF | CPU 3D, Matplotlib projected 2D, or explicit Plotly + Kaleido |
| .svg | Vector SVG | CPU 3D, Matplotlib projected 2D, or explicit Plotly + Kaleido |
| .html | Interactive 3D | Plotly (`[plotly]`) |
| .gif | Multi-frame animation | CPU or native GPU, plus `[animation]` |
| .mp4 | H.264 animation | CPU or native GPU, plus `[animation]` |

Use `--backend cpu|matplotlib|plotly|gpu`; there is no backend or representation fallback.
The `gpu` backend is opt-in for PNG, GIF, and MP4. The published extras are
`python -m pip install "atomaestro[gpu]"` and, for GIF/MP4,
`python -m pip install "atomaestro[gpu,animation]"`. This source checkout
installs the same extras with `python -m pip install -e ".[gpu]"` and
`python -m pip install -e ".[animation]"`.
Verify a usable adapter with `mat-vis capabilities --require gpu --json` before
rendering. Transparent primitives, dashed lines, text, per-vertex mesh
colors, per-endpoint line colors, and cube isosurface meshes fail explicitly.
Opaque meshes, instanced spheres, cylinders, and solid ellipsoids are drawn
on the device. Lines wider than one pixel, including the default unit-cell
edges, are composited from the GPU depth buffer inside each viewport,
together with depth-disabled lines, ORTEP hatch, and ORTEP principal axes.
That composite is the intended line pass, not a fallback. A depth-disabled
stroke stays in front of a depth-tested one. A depth-tested stroke is hidden
where the GPU depth is nearer than the stroke. The command never falls back
to CPU and does not substitute another surface preset or lighting rig for
the historical matte `studio_soft` shade. GPU output is not supersampled:
`scale`, `sphere_detail`, and `cylinder_sides` do not change the GPU image
size or the fixed instance meshes.
Base Atomaestro provides CPU 3D and Matplotlib projected 2D PNG/PDF/SVG, ORTEP, rings, polyhedra, and
ordinary structure inputs. Run `mat-vis capabilities --require FEATURE --json`
for an exact install command before using an optional frontend.

`.html` from `mat-vis render --backend plotly` is a complete interactive
document with Plotly.js inlined. Matplotlib remains the projected 2D
PNG/PDF/SVG exporter and cannot write that document. A host page that
should stay interactive uses an embeddable fragment instead of a
thumbnail. See [Interactive HTML](#interactive-html).

A large structure gets mesh batching in this HTML without a flag. It applies
when the plan has at least 400 atom, bond and periodic fade meshes and no atom
property colouring. Batched files open faster, several times faster for very
large structures. They have no separate trace per atom or bond, translucent surfaces
that overlap may blend slightly differently, and the files are somewhat larger.
Hover labels still name each atom and bond. Pass `--no-batch-meshes` to switch
it off, or `--batch-meshes` to batch a smaller structure. With atom property
colouring the explicit flag has no effect and the result warns. See
[mesh batching](agents/interactive_html.md#batching-structure-meshes).

The native Plotly mesh represents atomic radii and bond thicknesses in Å.
The default molecular unit-cell placement keeps finite molecules intact
through display repeats. See [interactive scale and molecular packing](agents/scene_api.md#interactive-scale-and-repeated-molecular-packing).

`POST /api/v2/preview` is a separate, opt-in thumbnail API. It returns a
cached CPU PNG/WebP or an explicit GPU PNG for a catalog page that
supplies the structure, style, camera, and pixel size. Opening one
interactive viewer is a separate activation of the same render plan.
See [agents/preview_api.md](agents/preview_api.md).

### Annotation-free assets and projection sidecars

`--bare-asset` writes an RGBA PNG with a transparent background and no text,
legend, unit-cell decoration, compass or colorbar. The final image is geometry
for an external vector compositor, not another precomposed publication figure.
A `.projection.json` with the same basename is included. Use
`--projection-json PATH` to place that sidecar explicitly. `--asset-config PATH`
accepts geometry/style/clip arguments as JSON; see
[`agents/publication_assets.md`](agents/publication_assets.md).

`--hkl H K L` points the camera along the indexed plane normal using the
un-normalised reciprocal matrix of the source cell. It is different from a
real-space `[uvw]` direction. With `--hkl` the asset camera is framed
automatically to the drawn primitives of the final image (sphere radii,
per-atom radius overrides, ORTEP ellipsoids, cylinder radii, polyhedra, lines
and any drawn cell box). An asset config can specify one of `hkl`, `view_axis`
and `camera`. These orientations conflict with `--view-strategy`. For slabs,
`--camera-axis` refers to the slab lattice. Otherwise the general camera controls
supply the orientation.
The automatic fit includes transformed geometry and honours `--zoom` and
`--framing-margin`. Explicit camera position, target, clip or ortho scale
keeps the general camera. Asset rendering shares the general atom, bond,
disorder and ORTEP settings. Configured `render_spec` fields override them.
An explicit `--projection-json` writes only to the requested sidecar path.
Use distinct paths for inputs, image and sidecar. The JSON `view` object can
set individual fields. Explicit `--view` and boundary replica flags take precedence.
The JSON receipt records the recommended direction and final target under
`camera_fit` when the general camera selects the direction.
`--px-per-angstrom PX` fixes the final orthographic physical scale from the
actual viewport height; content outside that window is clipped. It overrides
a `px_per_angstrom` key in `--asset-config`.

Asset output is orthographic only. `--perspective` together with any asset
flag (`--bare-asset`, `--projection-json`, `--px-per-angstrom`, `--hkl`,
`--asset-config`) exits with status 2 and the error "perspective publication
output is not supported yet"; it is never silently rendered orthographic.
Asset output is CPU-only. It rejects explicit batch selection, overlay
files and source property colouring. For display-indexed colours, use
`scalar_values` in the asset config.

```bash
mat-vis render structure.cif -o asset.png --backend cpu --bare-asset
mat-vis render structure.cif -o indexed.png --hkl 1 1 0 \
  --px-per-angstrom 24 --projection-json indexed.projection.json --json
```

The sidecar's `world_to_pixel` matrix uses homogeneous column coordinates.
Top-level `px_per_angstrom`, final image/viewport sizes, camera basis and matrix
apply to the final output dimensions, not to internal sampling dimensions.
See [the projection and primitive API](agents/publication_assets.md) for exact
conventions, `net_edges`, `dashed_contacts`, scalar properties, and complete
molecule clipping.

### Frames and animations

| Flag | Default | Description |
|------|---------|-------------|
| --frame INDEX | 0 | Select one frame for PNG/PDF/SVG/HTML |
| --frame-range START:STOP[:STEP] | all | Python half-open frame slice for GIF/MP4 |
| --stride N | 1 | Keep every Nth selected animation frame |
| --fps FPS | 12 | Video playback rate; never used as physical simulation time |
| --frame-duration SECONDS | - | Alternative to `--fps`; seconds per frame |
| --repeat NX NY NZ | 1 1 1 | Repeat each periodic frame before workload selection, in both the general and batch renderers. Cube and non-periodic input are rejected by the general renderer |
| --workers N | automatic | Bound CPU animation workers |
| --display-time UNIT | off | Draw physical time in `fs`, `ps`, or `ns` on every frame |
| --time-step DT | - | MD integrator timestep |
| --time-step-unit UNIT | fs | Unit of `--time-step`: `fs`, `ps`, or `ns` |
| --dump-frequency STEPS | - | MD steps between stored frames when source metadata has no step |
| --first-frame-step STEP | 0 | Step represented by source frame 0 for the fallback mapping |
| --time-position CORNER | top-left | `top-left`, `top-right`, `bottom-left`, or `bottom-right` |
| --frame-field SPEC | - | Repeatable `NAME=SOURCE` field with optional role, unit, scale, and offset |
| --frame-label TEMPLATE | - | Format template over the declared frame-field names |
| --frame-label-position CORNER | top-left | Corner for the generic frame annotation |

GIF/MP4 require at least two selected frames. All selected frames use one camera,
canvas, and shared world-space viewport scale.

Physical time and playback time are independent. `--fps` controls only how fast
the movie plays. With `--display-time`, Atomaestro resolves time in this order:

1. per-frame `time_fs`, `time_ps`, or `time_ns`;
2. per-frame `timestep`, `step`, or `nstep`, multiplied by `--time-step`;
3. original source-frame index and `--dump-frequency`, offset by
   `--first-frame-step`, then multiplied by `--time-step`.

Selection by `--frame-range` and `--stride` never renumbers source frames, so
stride is not multiplied twice. If neither time nor step metadata exists,
`--time-step` and `--dump-frequency` are both required.

Generic frame annotations use one or more repeatable `--frame-field` values and
one `--frame-label` template. Sources are `index`, `metadata:KEY`,
`linear:START:STEP`, or `table:PATH:COLUMN`. Index, linear, and table lookup
all use the original source-frame index, so slicing and stride retain scientific
alignment. A field role is `progress`, `observable`, or `stage`; units are
recorded but appear only when explicitly written into the label template.
Table provenance includes the resolved path, column, row mapping, and SHA256.
Generic annotations and the physical-time shortcut are mutually exclusive.

Animations preserve one requested representation, camera, and backend
across every frame. Plotly GIF/MP4 is rejected explicitly. CPU and GPU are
the animation backends; Atomaestro never substitutes one frame backend for
another.

### Display options

| Flag | Default | Description |
|------|---------|-------------|
| --view MODE | auto | Periodic input uses unit_cell; nonperiodic or synthetic-cell input uses cluster. `asymmetric_unit` draws exactly the listed atoms, for P1 files too (no molecule completion or boundary replicas); use `unit_cell` for the full cell contents with both faces closed |
| --style STYLE | ball_stick | ball_stick, ball, space_filling, stick, ortep, wireframe, vdw, or flat_illustration |
| --shading MODE | smooth | smooth or flat mesh shading |
| --surface-material PRESET | current matte shade | CPU Blinn–Phong preset: `matte`, `clay` (matte with stronger form shading), `hard_plastic`, `metal_like`, or `glass_like`. Separate from `--shading smooth\|flat`. `metal` and `glass` are rejected. Presets other than `matte` with `--backend plotly` or `gpu` are rejected. `--renderer batch` with those presets errors; `auto` uses the general renderer |
| --backend BACKEND | cpu | cpu (3D), matplotlib (projected 2D), plotly, or explicit native GPU PNG/GIF/MP4; never selected by fallback |
| --batch-meshes / --no-batch-meshes | automatic | Merge compatible meshes in Plotly HTML. Automatic means on from 400 batchable meshes, without atom property colouring. `--batch-meshes` needs `--backend plotly` and `.html`, and warns and does nothing with atom property colouring. Independent of the CPU `--renderer batch` option. |
| --orthogonal | yes | Orthographic projection |
| --perspective | no | Perspective projection |
| --isovalue VALUE | automatic | Explicit positive cube isosurface magnitude |
| --isosurface-opacity VALUE | style default | Cube surface opacity in (0, 1] |
| --isosurface-mode MODE | surface | surface or complete triangulated wireframe |
| --isosurface-positive-color COLOR | #D55E00 | Positive cube phase colour |
| --isosurface-negative-color COLOR | #0072B2 | Negative cube phase colour |
| --isosurface-stride N | 2 | Marching-cubes grid stride on the `prepare_render` path. `1` is the fine mesh |
| --isosurface-smooth / --no-isosurface-smooth | off | Taubin-smooth each phase on the `prepare_render` path (`mat-vis render`, including `--backend plotly` geometry). Off keeps the raw marching-cubes mesh. The isovalue is unchanged. `build_cube_figure` / `build_figure` ignore it and stay raw marching cubes |
| --isosurface-wireframe-width VALUE | 1.0 | Wireframe line width in pixels |
| --isosurface-wireframe-opacity VALUE | 1.0 | Wireframe line opacity in [0, 1] |
| --isosurface-color-cube PATH | none | Second cube sampled in physical coordinates onto the isosurface |
| --isosurface-color-range MIN MAX | finite min/max | Colormap range; a constant field with no range uses the midpoint |
| --isosurface-color-center VALUE | none | Value placed at the middle of the colormap |
| --isosurface-colormap NAME | bgr | `bgr` or a Matplotlib colormap name |
| --isosurface-material NAME | historical Lambert pair | Surface-material id copied from the surface-material library (`matte`, `hard_plastic`, `metal_like`, `glass_like`). Not a private preset table, and not combined with the coefficient flags |
| --isosurface-ambient VALUE | 0.68 | Ambient weight. Not required to sum to 1 with diffuse |
| --isosurface-diffuse VALUE | 0.32 | Diffuse weight |
| --isosurface-specular VALUE | 0 | White highlight weight |
| --isosurface-shininess VALUE | 32 | Highlight exponent, at least 1 |
| --periodic-isosurface / --no-periodic-isosurface | off | Enable or disable scalar closure across cell faces |
| --lighting RIG | studio_soft | CPU rig: `studio_soft` (default, not retuned), `unlit`, or `studio_three_point` (CPU error, not a silent substitute). See [Lighting](#lighting) |
| --isosurface-density-mask | off | Opt-in high-density ceiling. Requires a density cube and a user cutoff. Does not change orbital or electron-density isosurfaces when omitted |
| --isosurface-density-cube PATH | ignored | Electron-density cube sampled at isosurface vertices only when the mask is on. Scalar values are e/Bohr³; e/Å³ is not converted |
| --isosurface-density-cutoff VALUE | none | User ρ_cut > 0 in e/Bohr³. Not chosen automatically and not defaulted to 0.05 |
| --periodic-isosurface | rejected | `mat-vis render` does not close the scalar grid across cell faces |
| --no-periodic-isosurface | off | Records that CPU meshes omit cell-face closure |

Static exports omit browser-only picking traces. Interactive HTML retains them.
For comparable cube panels, pass the same explicit `--isovalue` rather than
allowing each source to select its own percentile threshold.

`--surface-material` chooses a Blinn–Phong preset for the CPU renderer.
Omitting it, or passing `matte`, keeps the current default. `hard_plastic`
and `metal_like` add visible highlights on ball-and-stick atoms and bonds and
on cube isosurfaces. On a translucent surface those highlights are not
multiplied by the surface opacity. `glass_like` adds a view-angle rim:
the face-on center is clearer than `--isosurface-opacity`, and the silhouette
stays more opaque and colored. Fully opaque atoms and bonds stay opaque.
Element colors and isosurface phase or colormap colors stay. Isosurface
opacity stays 0.55 unless `--isosurface-opacity` is set, and that value still
scales `glass_like`. `metal` and `glass` are rejected. `clay`, `hard_plastic`,
`metal_like`, and `glass_like` with `--backend plotly` or `gpu` are rejected,
because those backends do not evaluate them. The array batch renderer
does not evaluate these presets; use `--renderer general`, which is what
`auto` selects for them.

```bash
mat-vis render structure.cif -o matte.png --backend cpu --renderer general
mat-vis render structure.cif -o plastic.png --backend cpu --renderer general \
  --surface-material hard_plastic
mat-vis render structure.cif -o metal-like.png --backend cpu --renderer general \
  --surface-material metal_like
mat-vis render orbital.cube -o glass.png --backend cpu --renderer general \
  --surface-material glass_like --isosurface-opacity 0.55
```
`--isosurface-density-mask` is off unless you set it. Omitting it leaves
orbital and electron-density isosurfaces unchanged, even when a density cube
and a cutoff are also present. The cutoff is in the density cube's scalar
values. Crossing triangles are clipped where the sampled field crosses ρ_cut.
An edge longer than one density voxel follows those samples, including a
same-side edge whose interior crosses ρ_cut, rather than the chord between
its marching-cubes endpoints. For electron density those values are atomic
units, e/Bohr³
(1 a.u. ≈ 6.748 e/Å³, so 0.05 a.u. ≈ 0.337 e/Å³). The command does not
convert e/Å³ and does not choose ρ_cut. 0.05 a.u. is a starting point some
NCI/RDG figures use for weak contacts. It is not a default, not an IRI
setting, and not a value to copy from a DFT convention onto a promolecular
field or from one descriptor onto another. Do not take it from a geometric
bond-midpoint density. State the mask and the cutoff in the figure caption.
Details and the promolecular cyclic-dimer check are in
[the cube API](agents/cube_api.md#density-mask).

`--periodic-isosurface` is an error on this command. CPU meshes do not close
the scalar grid across cell faces. `--no-periodic-isosurface` matches that
behavior. Style keys `isosurface_atom_mask_radius` and
`isosurface_min_volume_voxels` are not flags and are not applied here.

### Camera

Periodic structure renders with no isosurface default to an orthographic view
normal to the largest lattice face: `ab -> c*`, `ac -> b*`, or `bc -> a*`,
with `c*` winning equal-area ties. Nonperiodic inputs fit the atomic
coordinates and do not treat an ASE padding box as crystallographic data.
### Cell box default

A box around a drawing says that what it encloses is the content of the cell,
so it is drawn by default only for a periodic `unit_cell` view. `formula_unit`,
`asymmetric_unit`, `cluster` and nonperiodic inputs have no box. Use
`--view unit_cell` for cell contents, or `--show-cell` to force the box; it adds
the box only and expands nothing. An explicit flag, API value
(`RenderSpec.show_cell`), preset or config value, or Dash checkbox always wins.
Publication asset output (`--bare-asset`, `--asset-config`, `--projection-json`,
`--px-per-angstrom`, `--hkl`) draws no box unless asked (`--bare-asset` never
does). Hiding the box does not change the default camera direction.

When no cell site was generated by symmetry (a P1 CIF, or extxyz, POSCAR and
other input without symmetry), `asymmetric_unit` shows every atom of the cell.
`render` then reports `notices: [{code: asymmetric_unit_is_full_cell, message}]`
(a JSON key with `--json`, a printed line without), and the Dash status bar shows
the same message. It is information, not a warning. The decision follows the
per-site symmetry provenance, so a P1 file that preserves `_molcrys_asym_id`
from its source structure gets no notice.

Camera direction options are mutually exclusive. When `--no-cell` hides a real
periodic cell, automatic framing likewise fits the visible atoms rather than
hidden cell edges or vacuum padding. Orthographic auto-fit includes each atom's drawn sphere radius from the [atom radius policy](agents/scene_api.md#atom-radius-policy), so `--style vdw` and `--style space_filling` frame the full van der Waals spheres.

Cube and other isosurface renders use a different automatic fit. The frame is
the displayed atom spheres plus the isosurface vertices stored for drawing,
in the same origin-subtracted scene coordinates as the atoms, plus
`--framing-margin`. A density mask, a clip, or a smoother has to replace
those vertices first. An empty stored list is not filled back in from the
grid. Voxel-grid corners, the cube box, and cell-box or axis
lines do not own that frame, even when `--show-cell` draws the cell. A lobed
or elongated surface is viewed from its thin side with a small tilt, so a
2pz orbital reads as a dumbbell rather than a disk. A nearly round surface
uses a fixed diagonal (`[1, 1, 0.8]`), not `+z` and not `c*` merely because
the cube is cubic. `--camera-axis`, `--view-direction`, and
`--camera-position` still override that orientation. Explicit
`--camera-target` stays the look-at point in scene coordinates. Explicit
`--ortho-scale` stays the orthographic half-height in Å, requires
`--orthogonal`, and replaces the automatic scale (zoom and framing margin do
not modify it).

`--zoom` and `--framing-margin` apply on both the general renderer and the
batch renderer. `--zoom 1` is the historical fit. Values greater than 1 zoom
into the centre by shrinking the automatic orthographic half-height, and by
moving a fitted perspective camera closer. They do not change the view
direction. `--check --json` reports both fields on the camera request. There
is no `--camera-fit` flag; `camera_fit` is only a style/API field.

CPU and Plotly do not produce identical pixels. Plotly keeps the same target,
direction, up vector, and projection, but it does not honour CameraSpec
near/far planes or field of view exactly. Comparable cube panels should share
one recorded direction, up vector, projection, and viewport
(`uniform_camera` does this from a reference plan) and one explicit
`--isovalue`.

| Flag | Default | Description |
|------|---------|-------------|
| `--camera-axis [+\|-]a\|b\|c\|a*\|b*\|c*` | default view | Exact view along a real or reciprocal lattice axis (a leading `-` looks from the other side, for example `--camera-axis=-c*`; `--camera-axis -c*` also works). Alone it has zero tilt and a real lattice vector vertical (`c` for `a`, `a*`, `b`, `b*`; `b` for `c`, `c*`). Combine with `--yaw`, `--pitch`, `--vertical`. See [`agents/viewpoint_api.md`](agents/viewpoint_api.md) |
| `--view-direction X Y Z` | — | Cartesian direction from scene toward camera |
| `--camera-position X Y Z` | — | Explicit absolute Cartesian camera position in Å |
| `--view-strategy axis_tilt\|axis_search\|largest_face\|molecule\|content_pca` | `axis_tilt` for a scene with a cell, `molecule` without one, `content_pca` for an isosurface | Default-camera strategy ([`agents/viewpoint_api.md`](agents/viewpoint_api.md)). `axis_tilt` scores the 12 axis and sense candidates as drawn, with a locked real vertical and a constant 2 degree yaw and pitch. `axis_search` is an opt-in free search over axis, sense, vertical, yaw and pitch. `largest_face` is the exact largest-face normal. Cannot be combined with `--camera-axis`, `--view-direction` or `--camera-position`. `--json` reports the named view (`strategy`, `axis`, `sense`, `vertical`, `yaw`, `pitch`, score terms, reference canvas) under `camera_fit.viewpoint`. |
| `--view-tilt-weight LAMBDA` | `0.1` | With `axis_search`: weight of the tilt penalty `score + LAMBDA * tilt / 5 deg` |
| `--yaw DEG` | `0` | With `--camera-axis`: rotate the camera about the vertical lattice vector (positive toward screen-right) |
| `--pitch DEG` | `0` | With `--camera-axis`: rotate the camera up (positive) about the screen-right |
| `--vertical a\|b\|c` | convention | With `--camera-axis`: the real lattice vector that stands vertical. A vertical within 30 degrees of the view axis is rejected |
| `--camera-up X Y Z` | `+b` / `+Y`, or the long content axis for an isosurface | Preferred screen-up direction |
| `--camera-target X Y Z` | content or scene centre | Explicit Cartesian look-at target in scene angstroms, not the cube-file origin |
| `--camera-distance D` | `1.8` | Positive scene-fit multiplier for axis/direction views. Not a distance in Å |
| `--field-of-view DEG` | `45` | Perspective vertical field of view; requires `--perspective` |
| `--ortho-scale ANGSTROM` | fitted | Orthographic half-height; requires `--orthogonal`. Replaces the automatic scale |
| `--zoom FACTOR` | `1` | Automatic-fit zoom for general and batch renders. `>1` zooms into the centre |
| `--framing-margin FACTOR` | `1.12` | Multiplier on the automatic orthographic half-height for general and batch renders |
| `--camera-clip NEAR FAR` | fitted | Positive near/far clipping distances |

`--camera-up` is orthogonalized against the view direction. CPU is the default
static backend and needs neither Chrome nor Kaleido. Explicit Plotly static
export requires `[plotly-export]`; a failure is reported without substitution.

### Disorder

Atoms of one disorder alternative are bonded to each other and never to
another alternative of the same assembly. MolCrysKit decides the grouping;
CIF assemblies whose groups lie on top of each other are treated as one.
Disordered atoms and their bonds
take their opacity from the occupancy. This holds for CIF PART tags
(including negative PARTs) and for files that only give partial occupancies,
where the alternatives are inferred from the geometry. `render --json` and the
viewer status bar then carry a `disorder_inferred` notice, or
`disorder_inferred_ambiguous` when the grouping is a compromise or another
one fits nearly as well; add PART numbers to the CIF to settle it. A partial site with nothing competing for it
stays opaque. `--disorder none` draws everything opaque and keeps the bonds.

### Visibility toggles

| Flag | Default | Description |
|------|---------|-------------|
| `--show-hydrogen` / `--no-hydrogen` | on | Show/hide hydrogen atoms |
| `--disorder opacity\|none\|sector` | scene style | Use occupancy opacity for confirmed disorder, or draw those atoms and bonds opaque. `sector` also draws them opaque and leaves the empty fraction of each site as a background-coloured sector, counter-clockwise from the top |
| `--fade-periodic-bonds` / `--no-fade-periodic-bonds` | unset: on, off for a strict cell (`--no-boundary-replicas`) with a notice (general renderer) | Display-only: add one outward bond extension for every bond of a chain, layer or framework that leaves the drawn structure, fading along the bond toward the outside; what is drawn is unchanged. See below |
| `--periodic-bond-opacity ALPHA` | `0.0` | Opacity in `[0, 1]` at the outer tip of each outward periodic extension, as a fraction of the extension's core-side opacity |
| `--include-boundary-replicas` / `--no-boundary-replicas` | periodic input on | Unit-cell fragment copies; see below |
| `--show-cell` / `--no-cell` | auto | On only for a periodic `unit_cell` view (supercells included); see [Cell box default](#cell-box-default) |
| `--show-labels` / `--no-labels` | off | Show/hide atom labels; see [Atom labels](#atom-labels) |
| `--label-placement slots\|fixed` | `slots` | Where labels go: a free slot around each atom, or the fixed `(5, -5)` px offset; see [Atom labels](#atom-labels) |
| `--show-axes` / `--no-axes` | off | Show/hide the camera-projected crystallographic a/b/c compass |
| `--cell-color COLOR` | `#333333` | Unit-cell edge colour |
| `--cell-width PX` | 2.0 | Unit-cell edge width |
| `--cell-overlays JSON` | — | Auxiliary cells with independent matrix, origin, color, width, dash, alpha, and depth-test settings |

The cell and lattice compass are foreground overlays, so dense atoms, bonds,
or polyhedra do not depth-occlude them. `--monochrome` remains a rejected
legacy flag.

### Atom labels

`--show-labels` annotates atoms with their site labels. A label belongs to
its atom, so one rule decides what is shown and another where it goes. Both
are computed once from the render plan and the final camera and output size,
and the CPU PNG, SVG/PDF, Matplotlib and Plotly backends draw the same result.

- **Shown.** A label is drawn if and only if its atom is visible in the final
  image. At least a quarter (`VISIBLE_DISC_FRACTION = 0.25`) of the atom's
  projected disc must be inside the frame and not hidden by another opaque
  atom or bond. The atom's own sphere and its own bonds never hide it.
  Translucent atoms (disorder) are visible. A drawn label is complete and on
  top of the structure: it is never clipped by depth.
- **Where (`--label-placement slots`, the default).** Each label goes in one
  of 13 slots around its atom's disc: eight compass positions touching the disc,
  then five positions on the atom itself that are used only when the text
  colour contrasts with the atom colour (WCAG 4.5:1). A slot is acceptable when the
  text box is inside the frame, crosses no drawn cell edge, overlaps no other
  label, and hides less than 10% of any other visible atom's disc. Labels with
  the fewest acceptable slots choose first (ties by atom index), and each takes the
  acceptable slot that hides least, with a heavier penalty for lying on drawn
  bonds (a soft term: bonds never make a label drop), then the first in the order above.
  A label with no acceptable slot is **dropped**, never drawn on top of
  something. Text sizes are annotation units (8 pt at 96 dpi); structural
  geometry stays in Å.
- **`--label-placement fixed`.** Every visible atom's label is drawn at a fixed
  `(5, -5)` px offset with no collision handling and none dropped. Use it to
  reproduce renders from before label placement, or when no label may be
  omitted and overlaps are acceptable. The collision counts below show what
  you accept.
- **Colour.** One text colour for the whole render: near-black or white,
  whichever has the larger contrast ratio against `--background` (at least
  4.5:1 for every background). It does not depend on the element.

`--json` reports the layout under `labels` (also in `result.metadata.labels`):

```json
"labels": {
  "placement": "slots", "requested": 42, "placed": 34, "hidden": 2, "dropped": 6,
  "hidden_atoms": [0, 1], "dropped_atoms": [3, 11, 12, 22, 27, 32],
  "dropped_labels": ["C3", "..."],
  "collisions": {"label_atom": 0, "label_label": 0, "label_edge": 0, "label_bond": 0},
  "collisions_fixed_offset": {"label_atom": 28, "label_label": 23, "label_edge": 5, "label_bond": 0},
  "unmodelled_occluders": 0
}
```

`hidden` labels belong to atoms that are not visible; `dropped` labels belong
to visible atoms that found no slot. `collisions` counts what remains in the
drawn layout (label-atom pairs where a box hides at least 10% of another
atom's disc, intersecting label pairs, labels crossing a cell edge, and `label_bond`:
placed labels whose box is at least 10% covered by drawn bonds, a soft criterion that is minimised but never drops a label);
`collisions_fixed_offset` is the same count for the `fixed` offset at this view,
for comparison. When labels are dropped, `warnings` gets one notice naming the
atoms. A dropped label is not an error: choose another view, a larger
`--width`/`--height`, or `fixed`.
`unmodelled_occluders` counts opaque meshes other than atoms and bonds
(for example opaque polyhedron faces); they do not hide labels in this model.

The `--renderer batch` kernel (selected automatically from 100,000 atom-frames)
does not use this layout: its labels keep the earlier anchor depth test and the
fixed offset. GPU output rejects text primitives, the standalone WebGL viewer
draws no atom text, and the Dash viewer places its labels in world space. The
conformance ledger lists each gap (`tests/conformance/label_conformance.py`).

`--fade-periodic-bonds` applies in every `--view` (unit cell, formula unit,
asymmetric unit, cluster) and after `--repeat`, crops and slabs. The
extensions are the cuts of the drawn set: one per MolCrysKit bond from a
drawn atom to a periodic image that is not drawn
(`mat_viewer.scene.boundary`, see
[periodic boundary of the drawn set](agents/scene_api.md#periodic-boundary-of-the-drawn-set)).
There is no cell-face test, so a closed `--repeat` block gets extensions on
all of its outer faces. Without either flag the fade is on, except for a
strict cell (`--no-boundary-replicas`, or an asset with
`complete_molecules: false`): its cuts lead to the omitted face sites and
would fade inside the drawn cell box, so the default there is off and the
result's `warnings` carry one notice naming `--fade-periodic-bonds`
(`fade_periodic_bonds=True`). With an explicit `--fade-periodic-bonds` a
strict cell gets extensions on both sides of each periodic axis. An explicit
flag never produces the notice. No extension leaves
along a non-periodic axis. Only MolCrysKit bonds of a periodic component
(scene `_periodic_component_rank` of at least 1: a chain, layer, or
framework) extend. A finite molecule or ion in the same cell (rank 0) never
extends, even when one of its bonds crosses a cell face. An extension is a bond between two atoms and follows the
ordinary bond rules: it is not drawn when either endpoint is hidden
(`--no-hydrogen`, an `--atom-group` rule with `visible: false`). Its core-side
opacity is the opacity an ordinary bond between the same two atoms would
get: the lower endpoint occupancy when either endpoint is confirmed
disorder (unless `--disorder none`), and the minor-disorder fade when either
endpoint is minor. An atom-group opacity on either endpoint can lower it
further. The fade then multiplies that opacity from 1 at the core side to
`--periodic-bond-opacity` at the outer tip. The flag always uses the general
renderer; `--renderer batch --fade-periodic-bonds` is rejected. The extension's periodic image is the same display image the drawn bonds
use (`source_image_identity` and `display_bond_records`). A stored-site
shift is not added to a wrapped-site `_image_shift`. Colour, radius, and
opacity are resolved once and shared by the CPU and Plotly backends. The CPU
backend draws a continuous ramp, Plotly a stepped one; `--backend gpu` and
`--backend matplotlib` omit the extensions with a plan warning. SVG and PDF
paint only the camera-facing wall of each fading cylinder, so the fill
opacity is the ramp value rather than a front-and-back composite.

`--include-boundary-replicas` and `--no-boundary-replicas` apply to
`--view unit_cell`. When neither flag is set, periodic input includes the
replicas and nonperiodic input does not. Both choices are invariant under an
integer lattice translation of the stored coordinates.

`--include-boundary-replicas` places each finite molecule so its anchor site
lies in the home cell, then copies the whole fragment when any member lies
near a face, edge, or corner. In a cell that also contains an extended
framework, that default still completes each finite molecule (periodic-component
rank 0, at least two atoms). Atoms of that molecule may sit outside the box.
A finite molecule longer than one lattice period, such as a chain that covers
1.4 cells, is still drawn as complete copies, whether its stored coordinates are
wrapped or continuous.
Framework sites stay on wrapped crystallographic positions, with the symmetric
0/1 images when replicas are on. `--no-boundary-replicas` is the explicit cut:
every site, including that molecule, is wrapped into the half-open home cell,
and the near-face copies are not added. The viewer Display token
`wrap_into_cell` (Unit cell scope) selects this strict wrap. Outside an
extended lattice, ball-and-stick, stick, wireframe, and ORTEP still draw
the periodic images required for a MolCrysKit bond that crosses a cell face,
and every such stick ends on a displayed atom. An extended component does
not grow that bonded-image shell. `--style ball`, `--style space_filling`, and `--style vdw`
do not add those bond-context images. Every sphere representation reads one
element table, MolCrysKit's van der Waals radii (Bondi for the usual organic
elements; A. Bondi, J. Phys. Chem. 1964, 68, 441; carbon is 1.70 Å), and
draws a fixed multiple of it: `ball_stick` 0.20×, `ball` 0.35×,
`space_filling` and `vdw` 1.0× (the full van der Waals sphere), always times
`--atom-scale` and never thinner than `--bond-radius`. `stick` draws every
atom at the bond radius. `D` uses hydrogen's value; an element the table
lacks uses a documented 2.0 Å fallback. `mck_overrides.vdw_radius_overrides`
is a bond-perception setting, not a radius override; `colors.atom_radius` in
the user config is. See the [atom radius policy](agents/scene_api.md#atom-radius-policy)
for the table of drawn radii. `flat_illustration` is a representation: unlit
filled atoms and stroke bonds, drawn with the default `material=mesh` and
`--shading smooth`. It does not select `material=flat` (the billboard
technique) or `--shading flat`. Those flags stay available on `ball_stick`.
A Python caller can also pass
`include_cross_boundary_bond_endpoints=False` (the viewer `wrap_into_cell`
token does this together with `include_boundary_replicas=False`) to keep only
the wrapped sites and omit the crossing sticks. Display does not change source
coordinates, bond identity, or the stored periodic shifts.

### Numeric parameters

| Flag | Default | Range | Description |
|------|---------|-------|-------------|
| `--atom-scale` | 1.0 | 0.3–1.8 | Multiplies each atom's drawn radius (representation scale × van der Waals radius) before the floor |
| `--bond-radius` | 0.15 | 0.05–0.40 | Bond cylinder radius (Å); also the floor of every drawn atom radius |
| `--min-atom-radius` | unset | ≥ 0 | Element-agnostic floor in Å that replaces the bond-radius floor for every atom (was an H/D-only floor defaulting to 1.5 × bond radius) |
| `--bond-scale` | loader default | > 0 | MolCrysKit bond-perception coefficient; does not change visual bond radius |
| `--bond-threshold ELEMENT1,ELEMENT2=CUTOFF` | none | CUTOFF > 0 | Pair-specific MolCrysKit cutoff; repeat for multiple element pairs |
| `--camera-distance` | 1.8 | > 0 | Scene-fit multiplier (not Å) |
| `--width` | 900 | — | Image width in pixels |
| `--height` | 720 | — | Image height in pixels |
| `--scale` | 2 | 1–4 | Supersampling factor (effective DPI = 72 × scale) |
| `--sphere-detail LAT LON` | 12 20 | LAT >= 2, LON >= 3 | Sphere and ellipsoid mesh resolution |
| `--cylinder-sides N` | 12 | N >= 3 | Bond-cylinder mesh resolution |

### Depth fading

`--depth-fade FRACTION` blends atoms and bonds toward the background with
depth. The nearest atom keeps its colour. The farthest one is blended by
FRACTION, or by less when the structure is thinner than `--depth-fade-span`
(default 8 Å), so a flat molecule is not faded as strongly as a crystal. This
is a depth cue, not transparency: geometry and occlusion do not change. It is
computed for the camera of the render and uses the general renderer.

```bash
mat-vis render structure.cif -o flat.png --lighting unlit --depth-fade 0.3 \
  --atom-group all outline_width=0.03 --bond-group all outline_width=0.02
```

### Lighting

`--lighting` chooses the CPU rig. The default is `studio_soft`, the current
camera-space direction `(-0.32, 0.42, 1.0)`. Omitting the flag is the same
image. `unlit` turns shading off on the general CPU renderer (atoms, bonds,
and isosurfaces). `studio_three_point` is a named multi-light contract: the
CPU renderer raises and does not substitute `studio_soft`. Naming a rig
without this flag does not change the picture.

`studio_soft` is the publication default for ball-and-stick, orbitals,
density, and Hirshfeld surfaces. `unlit` is for color-critical NCI/IRI plots,
not the journal default for orbitals, density, or Hirshfeld.
`--surface-material hard_plastic` or `metal_like` does not switch the rig.
`--publication-style` stays rejected; it is not a lighting alias. Details:
[`agents/lighting.md`](agents/lighting.md).

```bash
mat-vis render structure.cif -o soft.png --backend cpu --renderer general
mat-vis render structure.cif -o flat.png --backend cpu --renderer general \
  --lighting unlit
```

### Selector-based mixed styles

Repeat `--atom-group` and `--bond-group` in later-wins order. Each occurrence
uses one selector token followed by one or more `KEY=VALUE` overrides:

```bash
mat-vis render structure.extxyz -o mixed.png \
  --atom-group all style=ball \
  --atom-group molecule:0 style=ball_stick material=mesh \
  --bond-group between:C,N style=wireframe color=#336699
```

Atom selectors are `all`, `minor`, `major`, `element:...`, `label:...`,
`index:...`, `fragment:...`, `fragment-index:...`, and `molecule:...`.
`fragment` selects a fragment label; `fragment-index` selects its numeric index.
Join clauses with `+` for AND, for example `element:O+minor`. Atom overrides are
`color`, `color_light`,
`visible`, `opacity`, `style`, `material`, and the marks `outline_width`,
`outline_color`, `outline_dash`, `halo_width`, `halo_color`, `halo_gap`,
`halo_layer`, and `depth_fade`
([details](agents/atom_groups_api.md#outlines-halos-and-depth-fading)).

Bond selectors are `all`, `minor`, `major`, `between:...`, `label:...`,
and `molecule:...` (or `molecules:...`). A molecule selector matches a bond
only when both endpoints have the same selected source-molecule index. It
does not match bonds between molecules or endpoints without source identity.
Bond overrides are `color`, `visible`, `opacity`, `style`, `radius_scale`,
`dash`, `outline_width`, `outline_color`, and `depth_fade`. Mark lengths are
in Å, and a dash is `ON,OFF`, for example `dash=0.12,0.1`.
Use `--check --json` to inspect the normalized rules without loading the input.

Atom and bond opacity are independent. To fade both atoms and bonds of the
same molecular components in a single depth-tested CPU scene, use:

```bash
mat-vis render structure.extxyz -o faded.png --backend cpu \
  --atom-group molecule:0,1 opacity=0.2 \
  --bond-group molecule:0,1 opacity=0.2
```

For a trajectory, check that the source molecule indices remain stable across
frames. The CPU renderer sorts transparent fragments by depth; an opaque
object can therefore occlude a translucent one, or be visible through it,
depending on their positions.

For CPU GIF/MP4, `--vector-overlays JSON` applies one fixed source-frame vector
overlay to every selected frame. This supports equilibrium-centred vibration
arrows over moving atoms; per-frame-changing vector fields require a future
separate contract.

### Colour and ORTEP

| Flag | Default | Description |
|------|---------|-------------|
| `--background` | `#FFFFFF` | Background hex colour |
| `--ortep-adp-mode` | unset (H/D as `fixed_hydrogen_radius`) | Size policy. Unset draws H/D as plain spheres at the fixed display radius and caps other atoms at the 0.08 Å² display ceiling, which is `fixed_hydrogen_radius`. `visual_clamped` draws display-capped ellipsoid symbols for every atom, H/D included. `crystallographic` draws measured ADPs for every atom. |
| `--ortep-hydrogen-radius` | 0.15 | H/D display radius in Å for `fixed_hydrogen_radius`, the unset default. Not a measured ADP. Fixed-radius H/D spheres carry no hatch, section, octant, or axis marks on any ORTEP path. When the size mode is unset and visible H/D sites declare anisotropic tensors in the input, the output warnings carry one notice that names `--ortep-adp-mode crystallographic`. Other modes ignore this radius. |
| `--ortep-probability` | 0.5 | Ellipsoid probability (0.0–1.0) |
| `--ortep-mode` | `ortep_axes` | ORTEP decoration: `ortep_solid`, `ortep_axes`, or `ortep_hatch` |
| `--aromatic-rings` | `bonds` | `bonds`, `circle`, or `disk` |
| `--missing-adp-policy` | `error` | ORTEP missing-ADP policy: `error` or explicit `sphere` placeholder |

`--style ortep` selects the representation. `--shading smooth|flat` selects
smooth or flat surface shading independently. `--ortep-mode` independently
adds no marks, principal axes, or hatch marks. A figure that sets neither
`--ortep-adp-mode` nor `--ortep-hydrogen-radius` draws H/D as plain spheres
at the 0.15 Å display radius, including sites with no ADP, because riding
H/D sites have no measured displacement parameters. The CPU/RenderPlan,
Plotly, mesh, flat publication, and standalone WebGL paths resolve the unset
mode the same way. Heavy atoms are drawn as under `visual_clamped`. To draw
hatched H/D symbols select `--ortep-adp-mode visual_clamped`; to draw
measured H/D ellipsoids select `--ortep-adp-mode crystallographic`.
A flat figure's outline uses the two-dimensional probability factor unless
`ortep_outline_contour` is `ellipsoid_silhouette`. The 0.025 Å² and
0.08 Å² ceilings are visual caps, not measured ADPs.

`ortep_hatch` draws the three principal-section ellipses of each thermal
ellipsoid and the hatch arcs in the octant that faces the camera. Each
section keeps the arc whose outward normal points toward the camera
(`normal · view > 0`). The hidden half is not drawn, including when the
ellipsoid is translucent and does not write a depth value. A section
viewed straight on is the silhouette and stays a closed ellipse. CPU,
Matplotlib, the GPU overlay, Plotly/HTML, and `material=flat` publication
figures use those same curves. Samples sit 0.3% outside the probability
ellipsoid so the stroke clears the surface; that factor is a visual depth
bias, not a probability radius. Flat figures scale the sections with the
two-dimensional probability factor of the flat ellipse. Mesh, CPU, and
Plotly figures use the three-dimensional probability factor of the
ellipsoid body. Neither scale is an ADP display cap.

Legacy `--config`, `--publication-*`, `--title`, and
`--subtitle` options are rejected by this agent-facing path instead of being
silently ignored. Polyhedron overlays remain available through repeatable
`--polyhedron` JSON objects plus `--polyhedron-site` and
`--polyhedron-cutoff`; they use the base CPU topology path and require no Web
module. An atom-level specification draws every matching visible centre by
default and colours each hull from its centre element, with same-hue face
lightness. The JSON `site` or `sites` keys and `--polyhedron-site` select
source atom indices; molecule-level selectors use source fragment indices. The
JSON `center_images:true` option works at both levels. At molecule level,
Atomaestro follows each displayed complete fragment image and translates the
center, ligand shell, and hull together. Receipts keep source and display counts
separate.

The same polyhedron path is used for animated CPU renders, so `--polyhedron`
stays depth-tested and frame-synchronous in GIF and MP4 output as well.

`--polyhedron-disorder` chooses which crystallographic disorder component is
used to build those shells. It is forwarded to MolCrysKit `find_polyhedra`.

| Value | Meaning |
|---|---|
| `major` | Default. Highest-occupancy component of each mutually exclusive family. |
| `exclusive` | One shell per orientation. |
| `as_refined` | Every refined site, including orientations fused into one molecule. |

A JSON `disorder_policy` on one `--polyhedron` object overrides the flag for
that overlay. The flag selects shell membership only; it does not change atom
opacity or which atoms are drawn. Molecule identification defaults to
`as_refined` and keeps every refined site. Only this shell flag defaults to
`major`.

`as_refined` keeps every refined site. `major` and `exclusive` query each
realization of the indexed molecule, so a fused displayed formula still
matches a split orientation. If a local or incomplete MolCrysKit build
lacks the realization helper, Atomaestro uses the as-loaded formula so
ordered shells still work. `exclusive`
draws one shell per full orientation. If the
chosen policy still cannot produce at
least four non-coplanar ligand points, `mat-vis render` exits with
`mattervis.polyhedron-shell-error/v1` (nested in `mattervis.error/v1` under
`--json`). The command does not invent ligand coordinates. The same error
is returned when four or more ligands are coplanar or collinear: Qhull
cannot build a volume, and the command does not invent faces. The topology
query keeps the reported coordination number and ligand coordinates, with
empty hull simplices. `gap_info.rejection_reason` is `not_a_3d_polyhedron`
when the ligand affine rank is below 3, and `qhull_numerical_failure` when
the points span 3D and Qhull still cannot build the simplex. Non-finite
coordinates use `qhull_numerical_failure` as well.

`--cell-overlays` and `--bond-scale` require the general renderer. An explicit batch request fails instead of silently dropping either option.


---

## `serve` — Browser viewer

The published extra is `python -m pip install "atomaestro[web]"`.
This source checkout uses `python -m pip install -e ".[web]"`.
The extra includes `plotly>=5,<8` and `dash>=2.18.2,<4.6`. Exact
versions live only in `requirements/ci-constraints.txt`.

Dash 2.18.2 through 3.x accept only a string for `dcc.Tab.label`. Those
releases show each scene name as that string and place the per-tab close
control in `scene-tab-close-row`. Dash 4.0 and later, through the
declared upper bound, accept a component label, and the close control
sits inside the tab. Both presentations select a scene through
`scene-tabs` and close it with the `tab-close` button. A `dash` extra
with no lower bound lets an existing Dash 2.18.2 install satisfy the
dependency, build the component label, and replace the viewer with the
layout error screen. Dash 4.6 and newer are outside the declared range.

```
mat-vis serve [options]
```

| Flag | Default | Description |
|------|---------|-------------|
| `--host` | `127.0.0.1` | Loopback interface to bind. A non-loopback host requires `ATOMAESTRO_API_TOKEN` |
| `--port` | `50001` | Port to expose |
| `--allow-external-presets` | off | Allow this process to save and load preset paths outside `.local`. Request bodies cannot enable it |
| `--cif` | — | CIF path to preload (repeat for multiple) |
| `--input` | — | Any supported structure/trajectory input to preload |
| `--input-format` | auto | Explicit format for an ambiguous `--input` |
| `--type-map` | — | LAMMPS atom-type order for `--input` |
| `--frame` | `0` | Frame of `--input`; Web v1 has no playback timeline |
| property-color flags | — | Same sidecar, field, reduction, range, and LUT flags as render |
| `--structure` | — | Limit catalog to named structure(s) |
| `--preset` | — | Preset JSON to load and save. A relative path is resolved against the directory `mat-vis serve` was started from |
| `--api-only` | — | Reserved for automation mode |

`mat-vis serve` starts Flask's single-process development server. It is a
local tool, not a production WSGI boundary, and it does not trust
forwarded client addresses. The default listen address is loopback.
Binding any other address is refused unless `ATOMAESTRO_API_TOKEN` is set
in the server environment. A token shorter than 32 characters is refused
for every bind; generate one with
`python -c "import secrets; print(secrets.token_urlsafe(32))"`. Do not put
that token on the command line.

Without a token, a loopback client whose Host is localhost or a loopback
address, including the local Dash page and a local REST or WebSocket
client, does not authenticate. A loopback connection that presents any
other Host is rejected, and so is a request carrying `Forwarded`,
`X-Forwarded-*`, or `Via`, because a same-host reverse proxy would
otherwise make outside callers look local. With a token set, every
client authenticates, the local browser included: it prompts for the
token as the HTTP Basic password (any user name). Authentication is
`Authorization: Bearer`, `Authorization: Basic` (the password is the
token), or `X-Atomaestro-Token`. A successful presented secret sets an
HttpOnly `SameSite=Strict` session cookie; the cookie is not the token,
and query-string tokens are ignored. Browser requests that carry `Origin`
or `Referer` must name this host. A `POST` under `/api/` may be
`application/json`, `multipart/form-data`, or empty with no content type.
`text/plain` and form-urlencoded bodies are rejected. `PUT`, `PATCH`,
and `DELETE` are not form submissions; a body-less `DELETE` remains
valid, and a cross-origin one is still rejected. Uploads are capped at
32 MiB and any other request body at 128 MiB; a larger body gets `413`.
The same decision covers `/api/v1/ws` and `/api/v2/ws`; a rejected
handshake gets `401` or `403` before the upgrade.

## tui — Terminal view

Ordinary structure input on the published release requires
`python -m pip install "atomaestro[tui]"`. This source checkout uses
`python -m pip install -e ".[tui]"`. Cube input on the published release
is `python -m pip install "atomaestro[cube,tui]"`; this checkout uses
`python -m pip install -e ".[cube,tui]"`. Resolve the command with
`mat-vis capabilities --require cube tui --json`. Use `mat-vis inspect --json`
for normal bounded agent diagnosis without installing Textual.

Open any supported structure or one trajectory frame without starting Dash:

~~~bash
mat-vis tui POSCAR
mat-vis tui trajectory.traj --frame 20
mat-vis tui run.dump --type-map O H --frame 20
~~~

The interactive ASCII view is the primary non-visual observation path. Use
--no-interaction only when a deterministic single frame is required;
--format structured remains an optional machine contract rather than the
source of chemical conclusions. --input-format, --type-map, and --frame use the
same shared IO contract as render.

Important options:

- --display auto|unit_cell|formula_unit|asymmetric_unit selects a canonical scene;
- --view a|b|c|diagonal|ab|ac|bc or explicit angles selects the camera;
- --projection, --zoom, and --center work in static and interactive modes;
- --show-minor and --hide-partial control crystallographic disorder;
- --width and --height bound static output exactly.

Interactive controls: q/e and w/z orbit, a/d roll, arrows or i/j/k/l pan, u/o
zoom, b/c/t/m/n/h/Shift+B/Shift+A toggle bonds/cell/labels/monochrome/minor
disorder/hydrogen/periodic boundary replicas/axes, Shift+L switches atom and
molecule levels, r resets the view, and x quits. Existing hydrogen atoms are
drawn unless `--no-hydrogen` is set. Boundary replicas stay hidden unless
`--boundary` is set. `--axes`
turns the triad on at startup in static, session, and interactive modes;
Shift+A toggles it afterwards. The scene is fitted into the rows above that
footer. Atom level draws element symbols, solid bonds, and `:` cell edges,
and drops labels that would overlap. Press s for
Select mode. There, arrows choose projected neighbors, Tab traverses stable
atom IDs, `[`/`]` traverse supplied chemical bonds, Enter pins, Esc clears, and a
mouse click uses the retained hit map. Press : for deterministic commands such
as `:select C12`, `:inspect`, `:stereo`, `:name`, and `:why`.

## Common recipes

### Publication-quality ball-and-stick (JACS style)

```bash
mat-vis render mol.cif -o fig.png \
  --view formula_unit \
  --atom-scale 0.9 --bond-radius 0.14 \
  --background "#FFFFFF" \
  --width 1200 --height 900 --scale 3
```

Hydrogen atoms present in the input are drawn. To hide them add
`--no-hydrogen`.

### Full unit cell overview

```bash
mat-vis render crystal.cif -o cell.png \
  --backend cpu --view unit_cell \
  --show-cell \
  --atom-scale 0.7 --bond-radius 0.12
```

Hydrogen atoms are drawn here too. For a dense cell where they hide the
framework, hide them explicitly with `--no-hydrogen`.

### ORTEP for crystallographic papers

```bash
mat-vis render crystal.cif -o ortep.pdf \
  --backend cpu --style ortep --shading flat \
  --ortep-mode ortep_hatch --show-labels \
  --ortep-probability 0.5 --ortep-adp-mode crystallographic --missing-adp-policy error
```

`crystallographic` draws the stored ADP of every atom, so riding H/D are drawn
as Uiso ellipsoids with the same marks as measured sites. Omit
`--ortep-adp-mode` to draw H/D as plain 0.15 Å spheres; heavy atoms then use
the 0.08 Å² display ceiling instead of their measured size.

### Orthographic projection (no foreshortening)

```bash
mat-vis render crystal.cif -o ortho.png \
  --orthogonal --atom-scale 1.0 --camera-distance 2.5
```

### Interactive HTML

`mat-vis render … -o figure.html --backend plotly` writes one complete
HTML document. Plotly.js is inlined, so opening the file or placing it
in an iframe does not request a CDN script. The lattice compass script
and the MatterVis host API travel with that document.

```bash
mat-vis render crystal.cif -o si_figure.html \
  --backend plotly --view unit_cell --show-hydrogen --show-labels
```

An embeddable fragment is the piece to insert into a host page. It has
no second `<html>` document. The fragment does not include Plotly.js;
the host loads Plotly.js and `mattervis-interactive.js` once, then
mounts any number of fragments. `include_plotlyjs="cdn"` and
`include_plotlyjs="directory"` are explicit script modes. A CDN script
does not replace an offline complete document.

```python
from mat_viewer.render.html_export import (
    compose_host_page,
    interactive_fragment,
    write_shared_interactive_assets,
)
from mat_viewer.render.plotly import build_figure

fragment = interactive_fragment(build_figure(plan, interactive=True), plan=plan)
write_shared_interactive_assets("site")
page = compose_host_page(
    [fragment, other_fragment],
    include_plotlyjs="directory",
)
```

`viewer.setCamera` takes the camera record already written into the
figure (`eye`, `center`, `up`, `projection`, and axis ranges).
`viewer.setStructure` and `viewer.setStyle` take a prepared export
payload (`mattervis.interactive-export/v1`), not a hand-built trace
list. `viewer.resize` fits the plot to its container. Several fragments
on one page keep separate scenes and separate compasses. The contract
is [agents/interactive_html.md](agents/interactive_html.md).

### Many structures on one interactive page

```bash
mat-vis board structures/*.cif -o board.html --title "Slab models" \
  --captions captions.json --shading flat
```

Every card rotates by dragging. A click enlarges it, where the wheel zooms and
Shift-drag moves it. The page switches between shaded and flat drawing and
filters cards by title, caption and fields. `--captions` is an object keyed by
card name: `{"mof5": {"title": "MOF-5", "caption": "...", "fields": {"Source": "COD"}}}`.

A card name is the file stem (`mof5.cif` is `mof5`). It is the default title and
the captions key. If several inputs share a stem, parent folders are added until
each name is different, always with `/`: `run1/POSCAR` and `run2/POSCAR`, or
`a/x` and `b/x`. Files in one folder that differ only in suffix keep it: `x.cif`
and `x.xyz`. A shared stem is not accepted as a captions key. Giving the same
path twice is an error.

Every card is scaled to fit on its own. Do not compare sizes between cards.

The file needs no network. It holds atom centres, radii and colours instead of
meshes, so a molecular crystal takes kilobytes. Polyhedra, isosurfaces,
ellipsoids and labels are not drawn; the command reports what it left out.

---

## Troubleshooting

### Optional capability is not installed

Ask the resolver instead of guessing packages:

```bash
mat-vis capabilities --require plotly-export --json
mat-vis capabilities --require web-screenshot --json
mat-vis capabilities --require static-web-export --json
mat-vis render structure.cif -o figure.png --backend plotly --check --json
```

Ordinary CPU PNG/PDF/SVG does not require Kaleido or Chrome.
Both Web screenshot aliases intentionally resolve to `[web,plotly-export]`;
the service frontend and its static-image encoder are separate capabilities.

### Large cell runs out of memory

For cells with >500 atoms, reduce supersampling:

```bash
mat-vis render big.cif -o fig.png --scale 1
```

If the scientific request is a local fragment, select it by a public molecule
or source identifier before rendering; `cluster` does not crop a periodic cell.

### Fonts not rendering correctly in PDF

Use a Unicode-capable font already available in the execution environment.
Atomaestro does not install operating-system packages automatically.

### Terminal depth and layers

`mat-vis tui INPUT` shows depth bands (`¹` front, `²` middle, `³` back;
ASCII-7: `^1`, `^2`, `^3`) and a persistent rotating a/b/c compass and scale
bar. `--no-depth` hides band suffixes and styling; `--no-axes` hides the compass.
Back bonds are dashed; crossing bonds have a gap in the farther line.
`h` toggles hydrogen, `Shift+B` toggles periodic boundary copies, and `Shift+A`
toggles the compass. Dense automatic atom labels retain element symbols.

`--parallax` or `g` enables experimental previous-rotation ghost markers.
`f` toggles depth slicing around the median layer; `,` / `.` step down/up.
Use `:slice c 2 0.25` for lattice layers, `:slice depth 3 1.0` for a depth
layer, and `:slice off` to restore the full picture. Adjacent layers are dim
and parenthesized; other layers are hidden. The CLI equivalents are
`--slice-axis c --slice-index 2 --slice-width 0.25`. Width is in fractional
coordinates for a/b/c and Angstrom for camera depth.

Agent JSONL sessions accept `set_slice`, `step_slice`, and
`rotation_sequence` (1–12 frames, default three 10-degree yaw steps); the latter
returns an `observations` array so each picture can be compared independently.
See [the TUI API](agents/tui_api.md) for the state and response contracts.

## Molecular focus and comparison

```bash
mat-vis focus structure.cif --focus 0 -o detail.png --html --keys
mat-vis focus structure.cif --spec detail.anchors.json -o replay.png
mat-vis focus left.cif right.cif --spec matched.json -o states.png --html
```

Use `--focus` with one or more zero-based source molecule indices for an
overview and detail of all displayed copies. Supply `--spec` for a saved
specification or a previous focus sidecar. Two inputs require explicit
correspondence and ordered fingerprints. Output is CPU PNG and a JSON sidecar.
`--html` adds an offline Plotly preview and `--keys` adds transparent lattice
direction keys. Read the [specification and limitations](agents/molecule_focus.md)
before interpreting pixel measurements.

Use distinct paths for inputs and outputs. Existing outputs must be writable
regular files. The command rejects symbolic links, stages all requested files
beside the PNG, then replaces each file individually with the sidecar last.
Use a separate output name for concurrent exports.
