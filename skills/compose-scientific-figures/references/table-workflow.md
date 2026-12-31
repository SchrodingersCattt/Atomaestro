# Source-linked table and SQL analysis
Use exact names in task.md and source fields, not examples. No hardcoded benchmark answers or assumptions.

The case_guard prepare command inventories the actual files and reports field names, data types, column missing/distinct/non-numeric counts, finite numeric ranges and summary values, small category counts, SQLite schema and row counts; output case-inventory.json is for inspection. Select the relevant source/table(s). The case_guard finalize tool checks actual result.json case ID, detectable required keys, optional JSON Schema (when available), and explicit file references. Ambiguous output contracts require manual reading. This is structure validation, not an independent scientific oracle.

## Run a plan
```json
{
  "source": "actual_input.csv",
  "cleaning": {
    "numeric_columns": ["time", "response"],
    "drop_missing": ["time", "response"]
  },
  "operations": [
    {"id":"group_stats","op":"describe","columns":["response"],"group":["cohort"]},
    {"id":"sample_counts","op":"frequency","columns":["cohort"]},
    {"id":"relations","op":"correlation","columns":["time","response"],"method":"pearson"},
    {"id":"fit","op":"ols","x":["time"],"y":"response"},
    {"id":"components","op":"pca","columns":["time","response"],"scale":true,"components":2}
  ]
}
```
This is an illustrative schema, not a suggested list of operations for any fixed case. Select only requested operations, actual fields and units. Relative paths resolve against the plan file directory. No cleaning by default: explicitly specify numeric coercion/drop-missing/drop-duplicates-on if and only if justified; order is numeric coercion then selected missing removal then duplicate keep-first on specified columns. Missing/invalid counts are distinct; original raw values remain in raw_snapshot.csv. Do not remove outliers unless task justifies a rule. For a task-specific filter or other preprocessing, write editable code plus source IDs and exact rule; the helper will not guess a predicate.

SQLite: choose actual table via "table" or a single read-only "query" with clear output aliases and a stable original ID/provenance in SELECT if required. Use appropriate WHERE, JOIN, GROUP BY, ORDER BY based on real schema and task; query result retained verbatim in raw_snapshot/cleaned and exact SQL in analysis-plan. If source is an already verified derived table containing the reserved __source_row__, set preserve_source_rows:true, not for arbitrary untrusted IDs.

Operations:
- describe: numeric count, sample SD (ddof=1), SEM, quartiles, mean, median/min/max, missing/invalid per group; non-numeric/undefined stats are null. group is optional list. ci95:true provides Student-t mean interval only if its assumptions and the task warrant it (SciPy).
- frequency: group counts and fractions of retained rows, explicitly includes missing levels; denominator noted.
- correlation: Pearson/Spearman with pairwise complete observations; invalid constant/insufficient pairs return null, each r has n.
- ols: linear OLS with intercept, one or more explicit numeric x fields and y, complete cases, reject rank deficiency; coefficient table and individual observed/fitted/residual data; report only in-sample RMSE/MAE/R² unless actual train/test validation is performed separately.
- pca: explicit columns and scale true (sample SD) or false (center only); eigenvalues/explained variance fraction, scores and loadings, center/scale and sign convention. No target/row ID leakage, choose appropriate features; do not infer causality.

Artifacts: raw_snapshot.csv, cleaned.csv with __source_row__, exclusions.csv, profile.json, analysis.json, per-operation .csv and -mapping.csv, predictions or scores/loadings if relevant, source copy when <=64MiB, analysis-plan.json, both editable scripts, manifest.json. Operation artifact names in analysis.json are relative to its directory; use output-root-relative names such as analysis/group_stats.csv when referring from final result.json. Run `python scripts/analyze_table.py verify /app/output/analysis` (or copied analyze_table.py in that directory). This checks manifest hashes, repeats the original declared analysis against the retained source bytes or verified original source, and compares actual source snapshot, cleaning/exclusions, results, operation CSVs and row mappings. Tampering even with updated hashes is detected. Exact replay may report roundoff differences across platforms; investigate rather than silently relaxing. For failed independent operations, analysis.json records complete or failed status per operation, preserves successful outputs and exits nonzero; use actual valid results. Use task-specific independent check of concrete numbers.

To plot cleaned.csv directly use plot_audit's plan with "preserve_source_rows": true. It keeps original row IDs, so plot mapping and analysis mapping remain connected. For aggregated output, retain upstream operation mapping; use actual aggregated values rather than double aggregation. A new plot plan from those derived rows should preserve that provenance in the final caption.

For an interactive graphic, plot_audit also emits echarts-option.json for scatter, time/numeric line, count/sum/mean/median bars without error, histogram count outlines, and nonmissing heatmaps. These options share exact primitive values and sensible scientific labels with the static figure. Error bars, boxplots remain static unless a custom interactive implementation is separately checked, preventing silent omission of uncertainty. Combine supported ECharts option with the matching figure.svg and actual CIF via the optional structure workflow. No external libraries/installation are needed for ordinary static plotting.
