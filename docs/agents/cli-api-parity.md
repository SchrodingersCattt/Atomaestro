# CLI and backend-neutral API parity

`mat-vis render` exposes every user-facing field in the backend-neutral
`ViewSpec`, `CameraSpec`, and `RenderSpec`. The CLI uses ordinary arguments for
scalar controls and repeatable selector rules for mixed styles.

| Public capability | CLI surface |
|---|---|
| Display mode | `--view` |
| Occupancy styling for confirmed disorder | `--disorder opacity\|none\|sector` |
| Depth cue: blend toward the background with depth (`RenderSpec.depth_fade`, `depth_fade_span`) | `--depth-fade`, `--depth-fade-span` |
| Unit-cell boundary replicas | `--include-boundary-replicas` / `--no-boundary-replicas` |
| Display-only outward periodic bond extensions with an along-bond fade (`RenderSpec.fade_periodic_bonds`, `periodic_bond_opacity`) | `--fade-periodic-bonds`, `--periodic-bond-opacity`; workbench `fade-periodic-bonds` and `periodic-bond-opacity`; `--check --json` reports both under `render` |
| Camera axis, direction, position, target, up, projection, fit distance, FOV, orthographic scale, zoom, framing margin, and clipping | `--camera-axis`, `--view-direction`, `--camera-position`, `--camera-target`, `--camera-up`, `--orthogonal` / `--perspective`, `--camera-distance`, `--field-of-view`, `--ortho-scale`, `--zoom`, `--framing-margin`, `--camera-clip` |
| Representation, shading, backend, canvas, background, atom/bond scale, visibility, cell, labels, rings, and ORTEP | Direct `mat-vis render` flags |
| Blinn–Phong surface preset for CPU atoms, bonds, and isosurfaces | `--surface-material matte\|clay\|hard_plastic\|metal_like\|glass_like` |
| Cube isosurface mode, phase colors, stride, shared shading material, and a second scalar cube sampled in physical coordinates | `--isosurface-mode`, `--isosurface-material`, `--isosurface-ambient`, `--isosurface-diffuse`, `--isosurface-specular`, `--isosurface-shininess`, `--isosurface-color-cube`, `--isosurface-color-range`, `--isosurface-color-center`, `--isosurface-colormap`, and the other `--isosurface-*` flags |
| Cube isosurface mode, phase colors, stride, material, a second scalar cube sampled in physical coordinates, and an opt-in density ceiling | `--isosurface-mode`, `--isosurface-color-cube`, `--isosurface-color-range`, `--isosurface-color-center`, `--isosurface-colormap`, `--isosurface-density-mask`, `--isosurface-density-cube`, `--isosurface-density-cutoff`, and the other `--isosurface-*` flags. `--periodic-isosurface` is rejected: CPU meshes do not close cell faces |
| Atom labels: shown only for visible atoms and placed in collision-free slots (`RenderSpec.show_labels`, `label_placement`); the layout is returned in `labels` of the render JSON and by `mat_viewer.render.overlay.labels.label_layout(plan, camera, canvas)` | `--show-labels`, `--label-placement slots\|fixed`; see [Atom labels](../cli.md#atom-labels) |
| Sphere and cylinder mesh quality | `--sphere-detail`, `--cylinder-sides` |
| CPU lighting rig (`studio_soft`, `unlit`; `studio_three_point` is rejected on CPU) | `--lighting` |
| Per-atom selector styles and materials | Repeatable `--atom-group` |
| Per-bond selector styles and paint | Repeatable `--bond-group` |
| World-space vectors | `--vector-overlays` |
| Auxiliary conventional/transformed/simulation cells | `--cell-overlays` |
| Coordination polyhedra | Repeatable `--polyhedron` |
| Polyhedron disorder component | `--polyhedron-disorder major\|exclusive\|as_refined`, or JSON `disorder_policy` |
| MolCrysKit bond-perception scale | `--bond-scale` |
| Frame selection and video speed | `--frame-range`, `--stride`, `--fps` |
| Physical simulation time labels | `--display-time`, `--time-step`, `--time-step-unit`, `--dump-frequency`, `--first-frame-step`, `--time-position` |
| Generic per-frame progress, observables, and stages | Repeatable `--frame-field`, plus `--frame-label` and `--frame-label-position` |

Intentionally programmatic objects remain API-only: a precompiled `RenderPlan`
and arbitrary in-memory `topology_data`. They are composition artifacts rather
than omitted end-user controls. `camera_fit` is a style field described in
`scene_api.md`, not a `mat-vis render` flag. `mat-vis render --check --json`
reports the normalized camera, including `zoom` and `framing_margin`,
mesh-quality settings, and selector groups without loading the source.
