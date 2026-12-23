# Whole molecular focus

## Reproducible molecular figures

Run this on the synthetic skewed cell from the repository root. The first
command bootstraps the structure fingerprint and the exact selection. The
second replays the saved specification. Install the Plotly extra for HTML.

```sh
cell=tests/fixtures/synthetic_scope_disorder.cif
mat-vis focus "$cell" --focus 0 -o overview.png --keys --html
mat-vis focus "$cell" --spec overview.anchors.json -o repeat.png
```

Use one input for `single` or `detail`, two in left-to-right order for
`paired` or `overlay`. Pass a JSON object or the saved sidecar to
`--spec`. Only frame zero is loaded. The nested `spec` is also accepted by
`mat_viewer.display.focus_export.export_focus([left_path, right_path], spec,
"states.png", interactive=True, keys=True)`. For loaded bundles use
`mat_viewer.display.molecule_focus.focus_views` with the specification as
keyword arguments, converting a JSON fade object to `ContextFade(**fade)`.
It returns the resolved plan and metadata. Pass that plan to
`mat_viewer.display.focus_export.interactive_figure` or the CPU renderer.
The offline exporter adds camera linking to paired Plotly scenes.

| Spec field | Contract |
| --- | --- |
| `mode`, `revisions` | Required. Provide one ordered fingerprint per input. Regenerate the selection after source changes. |
| `scope`, `targets` | Required for a single input. See the three seed formats below. |
| `pair_scope`, `pairs` | For two states supply the complete explicit mapping described below. |
| `width`, `height` | Pixels per panel, default 720 square. For an 85 mm panel at 600 dpi use 2008 pixels. |
| `direction`, `detail_direction` | Cartesian vectors pointing toward the camera. The second optionally changes only the detail view. For perpendicular views try [0,1,0] and [0,0,1]. All cameras are orthographic. |
| `local`, `padding_A` | In single, paired or overlay mode set local true for a focus crop with extra physical padding (default 0.5 Å). Detail mode always displays an overview and an independently fitted crop. Context remains in the plan and depth range. |
| `include` | One list of required instance keys per input. Each expands to a whole manifested molecular copy. The local fit includes these neighbors and all copies of every focus molecule. An invalid key or a fully transparent required primitive fails. |
| `scale_bars` | Defaults to true. Each panel must be at least 128 px per axis. The world length and both final PNG endpoints are recorded. Disable for bare figures. |
| `repeat`, `show_cell` | Positive integer [a,b,c] counts use the existing repeat transform. Select instance IDs from that drawing. show_cell draws the input unit cell. |
| Boundary copies | A molecule crossing a cell face is drawn once per side. Copies in another cell end in `\|copy:a,b,c`, so every key in `anchors` names one drawn atom. |
| `focus_style`, `context_style` | Focus uses ball_stick or solid ortep with crystallographic ADPs (ortep_probability defaults to 0.5, missing ADPs fail). Context uses wireframe or ball_stick. |
| `atom_scale`, `bond_radius`, `atom_groups`, `bond_groups` | Existing render options and group selectors. The policy owns representations. Group color, radius and opacity use normal per-property precedence. Visibility exclusions are rejected. Explicit group opacity replaces the disorder weight before the fade. Persistent interactive selection stays unchanged. |
| `context_opacity`, `fade` | Use a constant in [0,1] or an object with near_A, far_A, near_alpha and far_alpha. A fade takes precedence. |
| `registration` | Required for overlay, optional for paired. A supplied finite 4×4 rigid transform multiplies homogeneous right-state Cartesian columns into the left frame. Translation uses Å. Reflections, scaling and shear fail. Identity explicitly requests the original frame. |
| `moving_alpha`, `displacements` | Overlay multiplies the moving state's resolved alpha by moving_alpha (default 0.55). With instance pairs only, displacements true draws absolute vectors from each left centre to its registered right centre. Zero vectors are recorded without a glyph. |

For example, take a two-state mapping prepared as below and save a registered
overlay. Replace the identity with your verified transform if needed.

```python
mapping.update(
    mode="overlay", local=True, displacements=True,
    registration=[[1,0,0,0],[0,1,0,0],[0,0,1,0],[0,0,0,1]],
    fade={"near_A":1,"far_A":11,"near_alpha":0.8,"far_alpha":0.1},
)
Path("overlay.json").write_text(json.dumps(mapping))
```

```sh
mat-vis focus left.cif right.cif --spec overlay.json -o overlay.png --keys --html
```

For each input/view the sidecar carries its viewport name, structure
fingerprint, cell, direction key and anchors. In overlay mode two records
share one viewport. The moving side retains source_world_A before registration.
in_view tests centre clipping and cannot determine occlusion. visible_bounds_px
is the projected support box of nonzero-alpha geometry intersected with the
viewport, excluding scale marks, text size and stroke width. Both bounds
use upper-left and lower-right canvas coordinates. `--keys` exports each
projected lattice compass as an independent transparent PNG for placement
outside the data. Its pixels use the key's own coordinate system.

The optional offline HTML uses the same resolved primitive geometry,
colors and alpha. Paired panels share camera changes on release. Detail
panels orbit independently. Plotly WebGL transparency sorting, projection
and rasterization can differ from CPU output. HTML omits static scale marks
and explicitly identifies the measurement source. Use the CPU sidecar only
with its PNG hash. GPU and vector exports are unsupported by this command.

## Single-view API

```python
from mat_viewer.agent import load_structure
from mat_viewer.display.molecule_focus import ContextFade, focus_plan
from mat_viewer.render.cpu import render_png

bundle = load_structure("tests/fixtures/synthetic_scope_disorder.cif", frame=0).frames[0].bundle
plan, info = focus_plan(bundle, ["atom:source:0|disorder:0"], scope="molecule",
                        fade=ContextFade(1, 11, 0.8, 0.1))
render_png(plan, "focus.png")
```

Use `scope="molecule_indices"` with integer source molecule indices to
discover the `info["anchors"]` keys. With `scope="molecule"`, pass unique
displayed instance IDs from that revision. With `scope="source_site"`,
pass unique anchor `site_id` values. All three expand to **all manifested**
copies of each source molecule. Labels and trace order play no role.
The unit-cell view includes boundary copies and minor sites. It requires
known finite rank-zero molecules throughout. Mixed molecular/framework
scenes are rejected. Use ball_stick context for isolated sites that wireframe would hide. The existing group rules set wireframe first, then ball-and-stick on focus molecules and their
internal bonds. No changes are made to the source or persistent selection.

Each displayed endpoint uses its shortest Euclidean distance in Å to any
displayed focus centre, without minimum-image wrapping or screen-edge effects.
The multiplier follows clamped cubic smoothstep between near and far alpha.
Both coloured halves of a wire bond use the mean of its endpoint multipliers
times resolved disorder alpha. Focus keeps its occupancy weight. With no
fade, `context_opacity` supplies a constant multiplier (default 0.45).
Zero alpha retains graph, framing and anchors. Centres can be occluded.

Translucent intersections
follow CPU compositing and do not indicate depth or measured occupancy.
See the
[CLI example](../../examples/molecule_focus/README.md).

## Paired states

Run the single-view command on both inputs. Supply two
`structure_fingerprint` values in left-to-right order and, for instance scope, a list of
[**left instance ID**, **right instance ID**] rows. For a smoke test
using the same synthetic file on both sides, after generating
`focus.anchors.json` in the [example](../../examples/molecule_focus/README.md):

```python
import json
from pathlib import Path
from mat_viewer.display.molecule_focus import paired_focus_plan

revision = json.loads(Path("focus.anchors.json").read_text())["structure_fingerprint"]
mapping = {
    "revisions": [revision, revision],
    "pair_scope": "instance",
    "pairs": [
        ["atom:source:0|disorder:0", "atom:source:0|disorder:0"],
        ["atom:source:4|disorder:0", "atom:source:4|disorder:0"],
    ],
}
Path("pairs.json").write_text(json.dumps(mapping))
plan, details = paired_focus_plan(bundle, bundle, **mapping)
```

```sh
cell=tests/fixtures/synthetic_scope_disorder.cif
python -m examples.molecule_focus.compare "$cell" "$cell" pairs.json states.png --fade 1 11 .8 .1
```

For distinct states provide your own verified mapping in the same format.

- `pair_scope="instance"` (default) uses the keys of `anchors`. Include every
  displayed instance of each highlighted molecule exactly once. A whole
  molecule copy on one side must map to a single whole copy on the other.
  Copy identity within a panel is (`molecule_index`, `copy_shift`). The
  shift is relative to the unwrapped molecular home. The per-site `image`
  can differ within a molecule crossing a cell face. Copies may exchange
  places as a unit. Splitting a copy across images or reusing a target fails.
- `pair_scope="source"` uses the anchors' `site_id` values instead. Supply
  each selected source site once per side. For example, if a boundary C–O
  pair moves inside the cell and has two copies on the left and one on
  the right, supply two rows, one for C and one for O. Both panels retain
  all copies. The sidecar records only source correspondence in this mode.
  No displayed copies are paired, duplicated or dropped.

Molecules and source sites must correspond one-to-one. Element, assembly
and PART must agree. Occupancies may change. A valid mapping expresses the
caller's choice, with no chemical matching or alignment. Prepare both
structures in the desired common coordinate system upstream.

The two panels share a single orthographic camera fitted to the union of
both sets of primitives. Width and height options are per panel.
`states.anchors.json` stores the ordered panels, mapping and hashes. Each
panel contains anchors in final canvas pixels and the standard projection
payload with the combined plan hash, viewport offset and size, camera,
Å/pixel and world-to-pixel matrix. Multiply [x,y,z,1] as a column and
divide by w. The offset is already included. The paired convenience function defaults to whole-cell views without scale bars. Use focus_views for the full set of modes.
