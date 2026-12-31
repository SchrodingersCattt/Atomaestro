# Runtime and plot plan
Python 3.10+, pandas, numpy, matplotlib, Pillow. SQLite stdlib. SciPy for Spearman/Student-t intervals, openpyxl only for Excel, jsonschema optional for case JSON Schema. Use installed packages first, only install required dependencies if missing; do not install Atomaestro/ECharts for a pure tabular case.

```sh
python scripts/plot_audit.py inspect examples/example.csv
python scripts/plot_audit.py render examples/plan.json --out /app/output/figures/example
python scripts/plot_audit.py verify /app/output/figures/example
```
Example is synthetic formatting only: [sample](../examples/example.csv) and [plan](../examples/plan.json).

Plan JSON:
- source actual CSV/TSV/Excel/SQLite path; relative to plan directory or absolute. table or single read-only SELECT query for SQLite; optional sheet for Excel. Data dictionary units from case. preserve_source_rows true only when source is verified derived table containing __source_row__, validated positive unique integers.
- chart: scatter, line, bar, box, hist, correlation. x/y actual columns; group optional; box uses categorical x. correlation columns and method pearson/spearman. line x_kind datetime for dates or numeric by default.
- x_label/y_label required, title optional, units included when real. width_mm,height_mm,dpi >=300, font_size_pt (physical point size; default 9, set 10 if requested), xscale/yscale linear/log (positive numeric values only, not bar baselines).
- bar: aggregation count/mean/median/sum required; error none/sd/sem/ci95 (requires mean; n<2 undefined; ci95 Student-t interval assumes independent observations). histogram bins positive integer or ascending explicit numerical edges.

Keep exact preprocessing code/rules; duplicates retained and missing/invalid rows logged. Don't force unsupported charts; use custom editable analysis/plot scripts with actual values and verification. For grouped statistics make sample sizes and SD vs SEM vs CI explicit.

Outputs: original_input.<ext> (byte-identical copy <=64MiB), raw_snapshot.csv, plot_data.csv, mapping.csv, exclusions.csv, audit.json, caption.txt, figure.svg/png/pdf, plot.py, plan.json, optional echarts-option.json from canonical plotted primitives. The verify command independently reloads original input where retained, recalculates values and mapping, checks output hashes and PNG dimensions/dpi, and verifies interactive option against the same primitives. Replay from snapshot: python plot.py render plan.json --snapshot raw_snapshot.csv --out new-directory. The audit manifest is not official result.json; write actual case contract.

Rendered-output validation first checks actual categorical tick-label bounding boxes at the requested physical size and refuses proven overlaps rather than shrinking unreadably. It compares actual SVG text against exact category names, axis labels and legend groups, checks a nonblank PNG and an embedded-font record in PDF. Mathtext labels still require visual review. Optional font_family selects an installed font; use a font with complete glyph coverage for labels (including CJK). Missing glyphs fail explicitly rather than silently exporting boxes.

For a boxplot or mean/median bar, show_points:true overlays individual source observations with deterministic horizontal jitter; their unchanged y values and row IDs are recorded and replay-verified in overlay_points.csv. Do not overlay individual observations on count or sum bars. Interactive options remain unavailable for overlays rather than silently omitting points.
