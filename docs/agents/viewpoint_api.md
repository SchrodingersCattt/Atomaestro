# Viewpoint recommendation API

`mat_viewer.viewpoint.recommend_view` is the one function that chooses an
initial camera. `mat-vis render` (which also feeds static and HTML export),
the `recommend` camera action, the loader behind catalog, upload and
`mat-vis serve --cif`, and the TUI initial view all call it. An explicit
direction or camera from the caller or a preset is never replaced.

A view is named by five things: an **axis** (`a`, `b`, `c`, `a*`, `b*`,
`c*`), a **sense** (`+` or `-`), a **vertical** (a real lattice vector `a`,
`b` or `c`), a **yaw** and a **pitch** in degrees. The camera looks along
the axis. The vertical lattice vector projects exactly onto screen-up, so
its edges are vertical and there is no roll. Positive yaw moves the camera
toward the base view's screen-right (rotation about the vertical). Positive
pitch moves it up (rotation about the yawed screen-right).

```python
from mat_viewer.viewpoint import recommend_view, drawn_from_plan

rec = recommend_view(drawn_from_plan(plan), bundle.M, entry="render")
rec.axis, rec.sense, rec.vertical, rec.yaw, rec.pitch
rec.direction, rec.up            # unit vectors, scene toward camera
rec.to_dict()                    # JSON-safe diagnostics
```

## The default (`axis_tilt`)

Every scene with a cell uses `axis_tilt`:

- The vertical follows a fixed convention: `a`, `a*`, `b`, `b*` use `c`;
  `c` and `c*` use `b`. The default never switches it.
- The tilt is a constant yaw of +2 degrees and pitch of +2 degrees. It is
  fixed in degrees and does not depend on the output size or `--scale`.
- The 12 axis and sense candidates are scored as drawn and the lowest score
  `S = hA + 0.5 hE + 1.0 cE + 0.25 (1 - fill)` wins. `hA` is the
  hidden fraction of atom-disc area (an atom hidden only by its own bonds is
  not occluded), `hE` the hidden fraction of cell-edge length (hidden by an
  atom, a bond or a close edge in front), `cE` the fraction of visible atom
  area that has a cell edge drawn in front of it, and `fill` how well the
  projected content matches the frame's aspect ratio (1 is a match). Atom and bond radii are read from the render plan, so
  the score follows what is drawn.
- Among the candidates within a preference margin of 0.05 of the lowest
  score (`PREFERENCE_MARGIN`), the first in the fixed order `c*, a*, b*, c,
  a, b` (`+` before `-`) is taken. A noise-level score gap therefore does not
  flip the axis or the side between display modes of one structure. The
  JSON reports `best_score` (the lowest), `score` (the chosen one) and
  `preference_margin`.
- The score is computed on a fixed reference canvas (420 x 360 at scale 1,
  reported in the JSON as `reference_canvas`), so the choice does not change
  with the render size.

The score reads the render plan once: all candidates are scored from one
prepared plan with a vectorised depth buffer, with no scene rebuild per
candidate.

## Strategies

| Strategy | View |
|---|---|
| `axis_tilt` | The default for a scene with a cell (above). |
| `axis_search` | Opt-in free search (below). |
| `largest_face` | Exact axis view along the normal of the largest lattice face, zero tilt. |
| `molecule` | The default for a scene without a cell: look along the smallest-variance principal axis of the drawn atom centres, signs by positive third moment, up the middle axis (swapped for a portrait frame). When the two smallest variances are within 5 percent, the plane is swept in 15 degree steps (anchored on the atom farthest from the unique axis) and the lowest score wins. A collinear molecule is viewed across its line. |
| `content_pca` | Content-cloud direction used to frame isosurfaces ([`cube_api.md`](cube_api.md#auto-view)). Needs `content_points`. |

`selection` reports how the view was reached: `scored`, `search`,
`large_scene`, `lattice_only` (no structure to draw) or `molecule`. An unknown strategy raises
`ValueError`.

## Free search (opt-in)

`--view-strategy axis_search` (or `recommend_view(..., strategy="axis_search")`)
searches every axis, every sense, every admissible real vertical (a vertical
within 30 degrees of the view axis is not admissible; up is always the
positive vertical vector) and yaw and pitch from {0, +-2, +-3, +-5} degrees,
scoring `S + lambda * tilt / 5 deg` with `lambda = 0.1` (`--view-tilt-weight`
or `tilt_weight=`). The search has two stages: all axis, sense, vertical
combinations on the coarse angle grid {0, +-2, +-5}, then the full grid for
the best three. Ties go to the smaller tilt, then the axis order. The result
is always a nameable view, so it can be reproduced with `--camera-axis`,
`--vertical`, `--yaw` and `--pitch`. The JSON reports `tilt_weight` and
`candidates_scored`. A search on a unit cell with about 60 atoms scores a few
hundred candidates and takes several seconds.

## Explicit flags

`--camera-axis [+|-]AXIS` (write a negative sense as `--camera-axis=-c*`; the
space form `--camera-axis -c*` is also accepted) alone is the exact axis view (yaw and pitch zero)
with the real vertical of the convention. `--yaw`, `--pitch` and
`--vertical {a,b,c}` combine with it. A vertical that is inadmissible for the
axis is rejected with an error. These flags conflict with `--view-strategy`.

## Scope: what is scored

Only the drawn set is scored: atoms, bonds, periodic-fade stubs and the cell
box of the render plan that will be drawn (display mode, hydrogen and
representation included). Nothing depends on element or compound names.
Labels are not part of the score.

## Large scenes

More than `LARGE_SCENE_ATOMS = 2000` drawn atoms take one deterministic path
without scoring: the largest-face axis, the same vertical convention and the
same 2 degree yaw and pitch. The JSON reports `selection: large_scene`.
The same path is taken, with the reason in the JSON, when the estimated raster work of the drawn set exceeds `LARGE_SCENE_RASTER_WORK` (8e6 pixels; a degenerate cell with thousands of long fade stubs around two atoms, not an ordinary scene: a 1000-atom rock-salt block is about 3e6).

## Entry points

| Entry | View |
|---|---|
| `mat-vis render`, HTML export | Scored `axis_tilt` (or `molecule` without a cell). |
| `recommend` camera action (Dash, `POST /api/v2/camera/action`) | Builds the plan of the scene and scores it. |
| Loader (catalog, upload, `mat-vis serve --cif`) | A preset still wins. Otherwise the bundle is built with the lattice default, then the default is scored on the plan of the bundle's initial display state with the same function as `render` and the scene is rebuilt once if the view changed (`selection: scored`). |
| TUI | `a`, `b`, `c` keys are exact lattice axes with zero tilt and a real vertical; `auto` scores the plan of the loaded crystal, or applies the molecule rule without a cell. |
| Batch and animation renderers | With at most `LARGE_SCENE_ATOMS` drawn atoms in the first frame, the view is selected from the general plan of that first frame (built once, for view selection only) with the same function as `render`, and every frame uses that camera. Above it, the large-scene path applies: `lattice_camera` on the cell (times `--repeat`), largest-face axis, same vertical and tilt. The batch camera fit itself stays point-based. |

The cell box default is one definition,
`mat_viewer.structure.inspect.default_show_unit_cell`: on only for a periodic
`unit_cell` view, because a box around a formula or asymmetric unit reads as
the content of the cell. `render`, the Python API (`RenderSpec.show_cell=None`),
Dash (`style.show_unit_cell` unset means automatic) and the TUI all use it.
View selection is separate: a periodic crystal is scored with its cell edges
whether or not the box is drawn.

Projection is orthographic by default at every entry point; perspective is
an explicit option.

## Diagnostics

`ViewRecommendation.to_dict()` and `mat-vis render --json`
(`camera_fit.viewpoint`) carry `strategy`, `requested_strategy`, `entry`,
`defaults_version` (2), `axis`, `sense`, `vertical`, `yaw`, `pitch`, `score`,
`terms` (`hA`, `hE`, `cE`, `fill`), `selection`, `reference_canvas`,
`candidates_scored`, `tilt_weight` (search only) and `warnings`. Version 2
replaced the pre-axis_tilt defaults. The old search cache was removed, so no
pre-change view can be returned from a cache.

## Removed

The occlusion scorer (`auto_view_dir`), compound and element based
classification of the formula unit (`_classify_clusters`), the score weight
profiles (`VIEW_SCORE_WEIGHTS`, `--view-weights`), the depth-spread reward,
name-keyed presets and the browser upload default direction. There are no
shims for them.
