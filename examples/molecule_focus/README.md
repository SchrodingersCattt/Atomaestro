# Whole molecules in context

Highlight one or more source molecules in ball-and-stick and draw their
surroundings as translucent wireframe. From the checkout root, run

```sh
python -m examples.molecule_focus.render examples/molecule_focus/urea_1008775.cif \
    scripts/_outputs/urea.png --focus 1 --context-opacity 0.45
```

The command uses the CPU renderer and frame zero. The urea example has two
source molecules. Compare `--focus 0`, `--focus 1` and `--focus 0 1`.
Source indices are zero-based and apply to **every displayed copy** of each
selected molecule, including copies crossing a cell face. Choose a new
selection when the input structure changes. Pass `--direction X Y Z` for
a Cartesian direction pointing toward the camera.

For a calibrated overview and local crop with an offline orbit preview, run

```sh
mat-vis focus examples/molecule_focus/urea_1008775.cif --focus 1 -o detail.png --keys --html
mat-vis focus examples/molecule_focus/urea_1008775.cif --spec detail.anchors.json -o replay.png
```

See the [saved specification](../../docs/agents/molecule_focus.md) for
registered overlays, linked comparisons, required neighbors and repeats.

## Python

```python
from examples.molecule_focus.render import focus_plan
from mat_viewer.agent import load_structure
from mat_viewer.render.cpu import render_png

bundle = load_structure("examples/molecule_focus/urea_1008775.cif", frame=0).frames[0].bundle
plan, metadata = focus_plan(bundle, [1], context_opacity=0.45, width=960, height=960)
render_png(plan, "scripts/_outputs/urea_960.png")
```

The recipe uses the unit-cell loader with complete boundary copies. Ordered
atom and bond groups apply wireframe first, then balls and sticks to selected
atoms and internal bonds. A bond between different molecules stays wireframe.
Each wireframe half retains its endpoint colour. Its resolved disorder
weight is multiplied by `context_opacity` in [0, 1]. The same multiplier
applies to both halves. Ordered focus sites stay opaque and refined
alternatives retain their occupancy weights. Even at zero opacity the
context remains in the graph, frame and coordinate export.

## Reading the output

- `urea.png` contains a single orthographic view fitted to the whole scene.
- `urea.anchors.json` associates each displayed atom ID with its source site
  ID, source molecule index, lattice image relative to the wrapped site,
  disorder assembly and PART, occupancy, world coordinates in Å and projected
  centre in final PNG pixels. The origin is the upper-left edge and y increases
  downwards. A projected centre may be occluded. The file also records camera,
  pixels per Å, structure fingerprint, plan and PNG hashes, and warnings.
- When the renderer exports `write_projection_sidecar`, the same command writes
  `urea.projection.json` with the full world-to-pixel transform and physical scale
  of the final plan.

This CPU PNG example requires finite rank-zero components throughout.
Mixed molecular/framework scenes are unsupported. The example rejects
unknown selections, ambiguous instance IDs and isolated context atoms that
a wireframe would hide. Uniform opacity is the default. The single-view script uses CPU PNG. Use mat-vis focus for interactive previews and independently fitted details. Registration always requires an explicit transform.

The [paired command](../../docs/agents/molecule_focus.md#paired-states)
accepts caller-provided mappings. The default `pair_scope="instance"`
requires all displayed copies to correspond as whole molecules. With
unequal copy counts use `pair_scope="source"` and pair unique `site_id`
values. This makes no claim about which displayed copies correspond.

## Structure source

[Urea, COD 1008775](https://www.crystallography.net/cod/1008775.html) is
public-domain data from the Crystallography Open Database. The included
[CIF](urea_1008775.cif) preserves the original metadata and attribution to
Guth, Heger, Klein, Treutmann and Scheringer, *Zeitschrift für Kristallographie*
**153**, 237–254 (1980).

## Distance fade

From the checkout, use an exact anchor key from the same structure revision.
`--instance` selects the containing source molecule and **all displayed
copies**, including copies across the boundary.

```sh
python -m examples.molecule_focus.render tests/fixtures/synthetic_scope_disorder.cif \
  focus.png --instance 'atom:source:0|disorder:0' --fade 1 11 0.8 0.1
```

See the [Display API](../../docs/agents/molecule_focus.md) for scope and alpha rules.
