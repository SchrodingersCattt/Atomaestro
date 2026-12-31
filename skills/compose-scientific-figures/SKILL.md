---
name: compose-scientific-figures
description: "Use for source-linked statistical figures, publication-ready table/SQLite plots, and figures that combine a data chart with independently adjustable Atomaestro structure insets."
---

# Compose Scientific Figures

Read the actual scientific question, source data, data dictionary, units, and requested figure/output contract. Produce the result first, then verify the numeric and graphical evidence. Retain source rows; never silently invent or substitute data.

## If a case contract is supplied, start here

Locate the installed Skill directory (SKILL_ROOT, the directory containing SKILL.md). From the task working directory run `python "$SKILL_ROOT/scripts/case_guard.py" prepare --input /input --work /app/work` in Playground; draft the real result.json early with case_id and the original required keys. Then choose the direct route below. After producing required values and artifacts, run `python "$SKILL_ROOT/scripts/case_guard.py" finalize /app/output/result.json --input /input --out /app/output --check-only` and correct any missing or malformed references. Read [case contract](./references/case-contract.md) for other contract shapes.

## Choose one route

- Several statistics and figures from a table or SQLite database: read [batch studio](./references/studio-workflow.md); use [studio.py](./scripts/studio.py) with a single explicit task-selected plan. It preserves partial successes and reports artifact paths.
- Individual group summaries, frequency, correlation, OLS, PCA, or SQL: read [table workflow](./references/table-workflow.md); use [analyze_table.py](./scripts/analyze_table.py).
- One static or interactive scientific plot: read [chart selection](./references/analysis.md) and [plot runtime](./references/runtime.md); use [plot_audit.py](./scripts/plot_audit.py).
- Multi-panel quantitative figure: read [publication panels](./references/panels.md), then compose independently verified charts.
- Compose a chart with a real crystal/atomistic structure: read [structure composition](./references/structure-composition.md); use [compose_structure.py](./scripts/compose_structure.py). Atomaestro supplies the native 3D view and ECharts supplies an editable data chart. Export static PNG/SVG plus an interaction/representation recipe. Do not add decorative structures to unrelated tabular tasks.
- If the task supplies a machine-readable case and output contract, read [case contract](./references/case-contract.md) before starting; use [case_guard.py](./scripts/case_guard.py) to inspect the actual case and validate final output paths.

Use the absolute script path under SKILL_ROOT from the task working directory, or run the documented relative commands from the Skill directory. Plan source paths resolve relative to the plan file. Use actual input and output paths. Use the already installed scientific Python stack when available; for missing table dependencies install from [requirements.txt](./requirements.txt). Install the optional structural runtime only for real structure composition. The public Atomaestro runtime is also discoverable via `mat-vis skills list --json`.

## Verification

Always read [verification](./references/verification.md) before delivery. Preserve actual analysis, figure, caption, editable scripts, source row mapping, exclusions, units, and requested numerical conclusions. Inspect the actual figures visually. Do not claim scientific correctness simply because files are parseable or hashes match. The [validation](./references/validation.md) records synthetic checks; it is not a claim about arbitrary datasets.

For a standalone structural drawing use the existing `visualize-materials` skill instead. This skill is the composition and tabular-evidence route, not a replacement for native atomistic rendering.
