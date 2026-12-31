# Atomaestro Scientific Figure Studio: task-selected batch execution

The companion studio runner minimizes repeated setup, paths and final-artifact errors. It does not infer tasks from dataset names. Select only the required analysis and charts after reading the actual input contract.

Example (synthetic fields; replace with actual task fields):
```json
{
  "analysis": {
    "source": "/input/actual.csv",
    "operations": [{"id":"means","op":"describe","columns":["response"],"group":["treatment"]}]
  },
  "figures": [
    {"id":"distribution","source":"@cleaned","chart":"box","x":"treatment","y":"response","x_label":"Treatment","y_label":"Response (V)","width_mm":100,"height_mm":75,"dpi":300},
    {"id":"association","source":"@cleaned","chart":"scatter","x":"time","y":"response","group":"treatment","x_label":"Time (s)","y_label":"Response (V)","width_mm":120,"height_mm":85,"dpi":300}
  ]
}
```
Run:
```sh
python scripts/studio.py /app/work/studio-plan.json --out /app/output/studio
```
A new output directory is required for the first run. To recover from a failed figure, correct the plan (keep all prior figure IDs and the same analysis/source) and run again with --resume. Verified unchanged analysis and figures are rechecked and reused; a changed or failed figure receives a new retry directory, preserving past evidence. Link only accepted paths from the updated report in result.json. A changed/failed analysis requires a new output directory to modify its analysis plan; independent successful operations and cleaned table remain available even if another operation failed. Each complete/partial analysis is rerun against original source bytes and compared to actual CSVs, manifest, and result rows. If a plot fails, independent plots and successful analysis survive; the exit status is nonzero and the report identifies failures. Never report a failed artifact as complete. Read the report and the actual numeric results; use output-root relative paths (e.g., studio/figures/distribution/figure.svg). For plots from calculated PCA scores or other derived tables, use the actual operation output and retain upstream mapping. The studio preserves original row IDs on @cleaned, checks replay, artifact hashes, nonblank PNG, printable dimensions and SVG text. Inspect actual images visually, and use task-specific independent numerical checks. Mathematical labels may be fragmented in SVG and require visual review. The report is evidence, not the case's result.json. Include task-requested numerical results themselves, not only pointers to files. A partial report is not complete.

Visual design: choose intended comparison before plotting. Use scatter for continuous relations, box/histogram for distributions, line only for a meaningful ordered/time axis, and bars with linear zero baseline for group summaries. Report sample counts, actual units, SD/SEM/CI definition and justified exclusions. Choose accessible color plus distinct marker/hatch; don't claim statistical significance without a valid test. If an unsupported plot is requested, produce a custom editable script linked to exact analyzed values and validate this output, rather than forcing a supported chart.

Product: [Atomaestro](https://github.com/SchrodingersCattt/Atomaestro) provides native atomistic rendering and structural review. For real crystal input, use [structure composition](./structure-composition.md) to combine an independently adjustable molecular/crystal view with the data-derived chart, including static export. Do not add decorative crystal structures to unrelated tabular analyses.