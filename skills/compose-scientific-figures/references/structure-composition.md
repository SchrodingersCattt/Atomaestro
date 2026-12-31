# Structure Figure Studio (optional extension)
 
A data chart and atomistic structure can share a publication figure without flattening the data axes/text to a screenshot. ECharts uses its SVG renderer; Atomaestro supplies the native 3D scene. View A follows the live camera after dragging stops. View B can be pinned. Export chart + inset, side-by-side, two structural views, or chart + two structure views. A source/camera/layout recipe supports replay. 
 
## Progressive use
Only load this extension when actual structural input is relevant. For ordinary CSV/SQLite cases use the existing plot_audit script and the task contract; do not install a structural stack or invent a structure.
 
### Install
Use a fresh Python 3.10+ environment and Node/npm (only needed to prepare the local ECharts runtime).
 
```sh
python -m pip install "atomaestro[plotly] @ git+https://github.com/SchrodingersCattt/Atomaestro.git@25b1f4cb0cad96cf28fbec12620d940543d80381" gemmi matplotlib
npm pack echarts@5.6.0
tar -xzf echarts-5.6.0.tgz package/dist/echarts.min.js package/LICENSE package/NOTICE
python -m mat_viewer capabilities --require html --json
```
 
The runtime libraries are installed on demand, not bundled inside the text-only Skill. Retain the ECharts Apache-2.0 license and notice alongside distributed application artifacts. The generated HTML includes the official JS bundles and operates offline after generation. No machine-specific paths needed.
 
### Example with actual data
Public illustrative [CIF](../examples/MAF-4.cif), COD 7249359 (see [MAF-4 source](../examples/MAF-4-SOURCE.md)), not an official test case. The demo plots nine asymmetric-unit occupancies directly from the input, not an assumed dataset. H4A/B/C are 0.5; others are 1.0. The ORTEP inset is a local asymmetric-unit view with cell hidden to inspect partial sites; it is not a complete molecular ligand or MOF framework. Measured anisotropic displacement tensors are used for available sites; missing ADPs use explicit sphere fallback. 
 
```sh
python scripts/compose_structure.py examples/MAF-4.cif --occupancy-chart --echarts-js package/dist/echarts.min.js --out demo --style ortep --view asymmetric_unit --hide-cell --zoom 1.5
```
 
The [composer template](../scripts/composer-ui.html) is a local bundled resource. Open demo/index.html. Change orientation by dragging or axis presets. View A syncs after camera settles. Turn off Link live to A to keep a fixed A while setting B. Use inset size and position sliders; confirm that no mark or axis label is covered. Select width and 300/600 dpi. Export PNG, SVG, and Save recipe. Load the recipe on the same source, ECharts option and structure-render configuration to recreate captured cameras and layout. Export A/B PNG preserves the original uncropped native frame; the inset fits content by trimming white margins. Fitting is not a change to geometry or occupancy; the effective structural resolution remains limited by native pixels and geometry mesh quality (not just the composite dpi).
 
For a different actual dataset, first derive and validate an editable data chart with plot_audit (or task-specific analysis). Provide plot_audit figure.svg as --chart-svg and its verified echarts-option.json as --echarts-option, plus --echarts-js; alternatively supply an independently checked ECharts option for a custom plot. The JSON is not executable JS, and no external sources should be referenced. Use program-generated numeric arrays, exact unit/axis labels, meaningful marks, neutral white background, no decorative chart UI, compact axes/legends. Validate the ECharts numerical arrays against the retained plot_data.csv; the helper does not independently verify arbitrary ECharts JSON scientific mappings. Without ECharts the SVG is used as the vector chart, with the same layout/structure rendering.
 
```sh
python scripts/compose_structure.py actual.cif --chart-svg data-figure.svg --echarts-option data-chart-option.json --echarts-js package/dist/echarts.min.js --out composed --style ball_stick --view unit_cell
```
 
Style flags: --style ball_stick/ortep/wireframe/space_filling, --view, --direction, --zoom, --atom-scale, --bond-radius, --sphere-detail LAT LON, --cylinder-sides, --ortep-probability; periodic continuation fading by default, --no-fade for control. Keep unit cell visible for periodic-context figures; hide only for clearly labeled local view. Full unit-cell WebGL can be slow on software-only graphics; use a lighter geometry/interactive view where justified, or render full high-detail geometry separately with native CPU. Do not hide atoms or replace a full-cell scientific claim with an asymmetric-unit example.
 
### Outputs and self-check
- index.html: interactive composer; native.html: original renderer HTML; chart.svg: fallback chart; chart-option.json and plot_data.csv for the example; provenance.json with source, chart/option, style and engine hashes.
- figure.svg: vector chart labels, ticks, symbols and axes with embedded raster structural PNG; not a fully vector 3D rendering. figure.png: physical-width pixel dimensions and dpi pHYs metadata. figure-recipe.json: source/option/style hashes, captured camera states, crop and layout, controls.
- Preserve source CIF and chart generation code and actual plotted values. Report uncertainties, ADP fallback and crop/panel placement in caption. The user should inspect publication-scale figure and manually verify no overlap; no automatic scientific correctness claim.
 
For benchmark or other contract-based tasks, this optional example does not substitute for requested figures or demonstrate an improvement on arbitrary data. Use the actual assigned sources and requested outputs.

For a real compound-phase diffraction workflow, see the optional [PXRD live inset example](../examples/pxrd-insets/README.md): a published observed/calculated chart with two distinct native Atomaestro phase scenes placed inside the ECharts plotting area. This is not a substitute for refinement or a pure-tabular case.
