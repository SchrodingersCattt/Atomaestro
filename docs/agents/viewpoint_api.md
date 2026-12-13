# Viewpoint recommendation API

`mat_viewer.viewpoint.recommend_view` is the one function that chooses an
initial camera direction. Catalog loads, browser uploads, `mat-vis serve
--cif`, the `mat-vis render` default camera (which also feeds static and
HTML export) and the `recommend` camera action all call it. An explicit
direction or camera from the caller or a preset is never replaced.

```python
from mat_viewer.viewpoint import recommend_view

rec = recommend_view(bundle.raw_atoms, bundle.M, bundle.cell,
                     strategy="occlusion", compound_name=bundle.name,
                     molcrys_analysis=bundle.molcrys_analysis)
rec.direction, rec.up            # unit vectors, scene toward camera
rec.to_dict()                    # JSON-safe diagnostics
rec.camera_spec(target=(0, 0, 0), distance=20.0)  # backend-neutral CameraSpec
```

### Scope: the source formula unit

The `occlusion` strategy scores the source structure's MolCrysKit formula
unit (selected from `atoms` and `molcrys_analysis`), never the displayed
scene. A supercell, slab, crop or fragment selection on screen does not
change the input, so `recommend` returns the same direction for every
display mode of one structure.

## Strategies

| Strategy | Direction |
|---|---|
| `occlusion` | The projected-overlap scorer (`auto_view_dir`). It samples candidate directions, penalizes projected disk overlap with a depth term, and refines the best ones locally. |
| `largest_face` | Reciprocal normal of the largest lattice face, with the lattice up vector. |
| `content_pca` | Content-cloud direction used to frame isosurfaces ([`cube_api.md`](cube_api.md#auto-view)). Needs `content_points`. |
| `fixed` | A fixed direction: the diagonal `[1, 1, 1]/√3` with `+z` up unless the caller supplies one. |
| `auto` | Opt-in. `content_pca` when content points are given, otherwise `occlusion` when atoms are given, otherwise `largest_face`. `strategy` names the choice and `reason` says why. |

An unknown strategy raises `ValueError`. An explicitly requested strategy
without its inputs (for example `occlusion` with no atoms) raises
`ValueError`. An entry default without atoms falls back to `fixed` and
records the reason.

## Entry defaults (version 1)

`ENTRY_DEFAULT_STRATEGIES`, versioned by `VIEWPOINT_DEFAULTS_VERSION = 1`:

| Entry | Default | Note |
|---|---|---|
| `catalog` | `occlusion` | Unchanged. |
| `upload` (browser upload) | `occlusion` | Was the fixed diagonal. |
| `cli` (`mat-vis serve --cif`) | `occlusion` | Was the fixed diagonal. |
| `recommend` (camera action) | `occlusion` | New. |
| `render` (`mat-vis render`, HTML export) | `largest_face` | Unchanged; `content_pca` for an isosurface. |
| any other source | `fixed` | Unchanged (trajectory frames, operations, native and extension structures). |

A preset `camera` or `view_direction` for the structure still wins over
every default. Loads through `agent.load_structure` / `mat-vis render`
keep `fixed`, because the render camera chooses its own direction.
`build_loaded_crystal(..., view_strategy=...)` and
`build_loaded_crystal_from_atoms(..., view_strategy=...)` override the
default for one load; `view_strategy="fixed"` turns the recommendation off.

## Diagnostics

`ViewRecommendation.to_dict()` carries:

- `direction`, `up`, `strategy`, `requested_strategy`, `entry`,
  `defaults_version`, `reason`, and `axis` for `largest_face`.
- For `occlusion`: `score`, `terms` (per-term values before weighting),
  resolved `weights`, the top ranked coarse `candidates`,
  `candidates_scored`, `scored_atom_count`, `exclusions` (source atoms,
  atoms outside the formula unit, hydrogen, minor disorder, bonded and
  1–3 pairs, subsampled atoms), `scale_policy`, `selector`, `warnings`,
  and `cached`.
- `reference`: the largest-face direction for the same lattice, its axis,
  the angle to the chosen direction, and (when scored) its score and terms.
  This records how the scorer's choice differs from `largest_face`.

## Group selectors

`selector` names how scored atoms are grouped for the plane, depth and
crowding terms. `legacy_elements` (default) keeps the grouping
`auto_view_dir` has always used, so existing directions do not change.
`molecules` makes every MolCrysKit molecule one group and reads no element
symbols. A callable `(atoms) -> (primary_groups, secondary_groups)` is also
accepted; callable selectors are not cached. When a selector returns no
primary group, every scored atom forms one group and a warning says so.

## Cache and weights

Search results are cached by content (`mat_viewer.viewpoint.search_cache`).
The key holds:

- every field of every source atom dict, in atom order: positions, labels,
  elements, occupancy, disorder group and assembly, the loader's
  minor/major flags and every other field the MolCrysKit adapter reads;
- the lattice, the cell, the resolved weights, the selector and the size
  policy;
- for a supplied `molcrys_analysis`, a fingerprint of what the scorer reads
  from it: SiteRecord global and molecule indices, the bonded endpoint
  pairs, the formula-unit members and the molecule index and position
  tables. Two valid analyses of the same coordinates with different bonds
  or molecule assignment do not share an entry. Without a supplied
  analysis, the search computes one from the atoms and lattice already in
  the key.

The cache is checked before MolCrysKit analysis, so a hit costs no
analysis. Because the key holds the resolved weights, updating a profile
with `register_view_score_weights` changes the next recommendation. A
field that does not change the search can only cause a miss, never a wrong
hit. Equal inputs return equal directions; `clear_view_cache()` empties the
cache.

## Size policy

The dense scorer holds about ten `N x N` arrays per candidate direction.
`mat_viewer.viewpoint.scale` bounds the search by the scored atom count
`N` (non-hydrogen major atoms of the formula unit):

| `scale_policy` | When | Search |
|---|---|---|
| `fixed_fallback` | `N < 3` | Fixed direction `(0.174, 0.985, 0)`, up `+z`; no scoring. |
| `dense_pairs` | `N ≤ 256` | Unchanged dense scorer, 19 × 36 grid, top 8 refined. |
| `kdtree_pairs` | `256 < N ≤ 1536` | Same terms on projected pairs from a 2-D `cKDTree`; 10 × 18 grid, top 3 refined. |
| `kdtree_pairs_subsampled` | `N > 1536` | Every k-th scored atom (smallest k that keeps at most 1536), then `kdtree_pairs`. |
| `largest_face_fallback` | `N > 256` without SciPy | Largest-face direction, with a warning. |

Every choice depends only on `N`, so it is deterministic. The pair-sparse
scorer sums the same terms as the dense scorer; tests pin the two to the
same score. No wall-clock budget is part of this contract.

## Agreement across entries

For one structure and one explicit strategy, catalog load, upload load,
`mat-vis render --view-strategy`, and the `recommend` camera action receive
the same atoms, lattice and weights and return the same direction; the
tests compare unit directions with an absolute tolerance of `1e-9`. The
render `CameraSpec` and the Dash camera use that direction with their own
target and distance.

## Entry points

- Python: `recommend_view`, `search_view_direction`, `auto_view_dir`.
- Loader: `resolve_initial_view` in `mat_viewer.loader.initial_view`; the
  initial scene stores the diagnostics under the internal key
  `_view_recommendation` (not serialized by `scene_json`).
- CLI: `mat-vis render --view-strategy occlusion|largest_face|content_pca|auto`
  and `--view-weights JSON` (occlusion or auto only). See
  [`../cli.md`](../cli.md). The `--json` receipt reports the choice under
  `camera_fit.viewpoint`; `--check --json` reports `view_strategy`.
- HTTP and Dash: `POST /api/v2/camera/action` with
  `{"action": "recommend"}` and the canvas **Recommend** button. The
  search runs for the scene's source structure; if the scene, structure,
  geometry or camera changes before the camera is written, the write is
  dropped and the request returns 409. See
  [`dash_service.md`](dash_service.md).
