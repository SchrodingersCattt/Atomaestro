# Whole molecular focus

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
displayed instance IDs from that revision. Both expand to all manifested
copies of each source molecule. Labels and trace order play no role.
The unit-cell view includes boundary copies and minor sites. It requires
rank-zero molecules and rejects isolated context sites. The existing group
rules set wireframe first, then ball-and-stick on focus molecules and their
internal bonds. No changes are made to the source or persistent selection.

Each displayed endpoint uses its shortest Euclidean distance in Å to any
displayed focus centre, without minimum-image wrapping or screen-edge effects.
The multiplier follows clamped cubic smoothstep between near and far alpha.
Both coloured halves of a wire bond use the mean of its endpoint multipliers
times resolved disorder alpha. Focus keeps its occupancy weight. With no
fade, `context_opacity` supplies a constant multiplier (default 0.45).
Zero alpha retains graph, framing and anchors. Centres can be occluded.

Only the CPU PNG workflow is supported here. Translucent intersections
follow CPU compositing and do not indicate depth or measured occupancy.
No interactive, GPU or vector parity is claimed. See the
[CLI example](../../examples/molecule_focus/README.md).

## Paired states

Run the single-view command on both inputs. Supply two
`structure_fingerprint` values in left-to-right order and a list of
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
Include every displayed instance of each highlighted molecule exactly once.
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
divide by w. The offset is already included. These are whole-cell views
without independently zoomed insets or registered overlays.
