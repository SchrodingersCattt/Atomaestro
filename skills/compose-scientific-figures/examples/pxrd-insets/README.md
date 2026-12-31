# Example: live PXRD refinement with native phase insets

This is a reproducible, optional product demonstration, not an official benchmark answer and not a Rietveld refinement engine. Use only with genuine diffraction + phase structure information. The source is [Rowles (2022), second supplementary example](https://doi.org/10.1107/S1600576722003478/yr5087sup3.zip), also mirrored in the author's [public repository](https://github.com/rowlesmr/pdCIFplotter/blob/master/paper/second.zip). Attribution belongs to the original data authors. The fit is published, not performed by this Skill. No raw third-party dataset is bundled.

Install the documented Atomaestro structural runtime (see [composition](../../references/structure-composition.md)), including the optional Plotly backend, plus gemmi/numpy/pandas/Pillow. Download the public source ZIP and extract only second/second.cif. The inspected source CIF SHA-256 is 6ee89f9694c08a950ae714ced18499d4d9ea11a964c515b3a41ec5c4f73786af. Use [extract.py](./extract.py), [build.py](./build.py), and the [template](./template.html). Choose the explicit 303 K diffraction block degussa.raw_10000. Real fit points, phase block links, observed/calculated differences, reflections, weights, and Rwp are retained.

```sh
python extract.py second.cif --block degussa.raw_10000 --source-url https://doi.org/10.1107/S1600576722003478/yr5087sup3.zip --out inputs
```

Render the two verified phase blocks with native Atomaestro (both live HTML and initial thumbnails):
```sh
mat-vis render inputs/phase-1.cif -o inputs/phase-1.html --backend plotly --view unit_cell --style ball --orthogonal --show-cell --no-axes --no-labels --background '#FFFFFF' --view-direction 1 1 0.8 --width 600 --height 440 --polyhedron '{"center":"Ti","ligand":"O","level":"atom","color":"#76A9BA"}'
mat-vis render inputs/phase-1.cif -o inputs/phase-1.png --backend cpu --view unit_cell --style ball --orthogonal --show-cell --no-axes --no-labels --background '#FFFFFF' --view-direction 1 1 0.8 --width 850 --height 730 --polyhedron '{"center":"Ti","ligand":"O","level":"atom","color":"#76A9BA"}'
mat-vis render inputs/phase-2.cif -o inputs/phase-2.html --backend plotly --view unit_cell --style ball --orthogonal --show-cell --no-axes --no-labels --background '#FFFFFF' --view-direction 1 1 0.8 --width 600 --height 440 --polyhedron '{"center":"Ti","ligand":"O","level":"atom","color":"#C49A6C"}'
mat-vis render inputs/phase-2.cif -o inputs/phase-2.png --backend cpu --view unit_cell --style ball --orthogonal --show-cell --no-axes --no-labels --background '#FFFFFF' --view-direction 1 1 0.8 --width 850 --height 730 --polyhedron '{"center":"Ti","ligand":"O","level":"atom","color":"#C49A6C"}'
```

Build the self-contained HTML:
```sh
python build.py inputs --echarts-js package/dist/echarts.min.js --material TiO2 --out pxrd.html
```

Use local ECharts 5.6.0 as documented in structure composition; retain its license and notice when redistributing the generated HTML. Open the portable HTML: the ECharts data graph uses all observed and calculated points, and the two distinct native Atomaestro scenes are true insets inside the plot. Each structure can be dragged to rotate and scrolled to zoom independently; drag the phase title to reposition its entire inset and its lower-right corner to resize the inset. The data graph also supports independent linked-axis zoom. Export SVG or 300 dpi PNG captures the current camera and inset positions; the export guard rejects an inset that obscures plotted observations/fit points (move its phase title into blank space); the recipe saves camera, chart zoom, positions, and inset sizes. The chart is vector SVG; captured structure views are embedded rasters. Do not claim the composite is fully vector in 3D. The exported figure is A4 full width (210 mm) with Arial 10 pt main text; indices use 7 pt. Chemical formula digits and the wp index of italic R use real HTML subscripts and matching SVG tspan typography. Inspect the final fit, camera/geometry, labels and any inset overlap before publication. A native viewer that cannot load is flagged; export requires live captures rather than silently using misleading thumbnails.

Actual validated source example: 6313 paired observations/calculated values, 58 phase reflection positions, 86.6(4) and 13.4(4) wt%, original Rwp 17.557% and independently recomputed 17.5565%. Both real native views loaded; mouse drag changed a camera and 300 dpi export was validated. Pure tabular tasks should not load or install this optional example.
