---
name: compose-scientific-figures
description: "Use for source-linked statistical figures, publication-ready table/SQLite plots, and figures that combine a data chart with independently adjustable Atomaestro structure insets."
---

# Compose Scientific Figures

Read the actual scientific question, source data, data dictionary, units, and requested figure/output contract. Produce the result first, then verify the numeric and graphical evidence. Retain source rows; never silently invent or substitute data.

## One-pass task workflow

Set SKILL_ROOT to the actual installed directory containing this SKILL.md (normally /skills/weekly-skill in Playground); substitute that directory into the commands.

1. Read actual task.md, case.json, dictionary, and table/SQLite schema. In Playground, run `python "$SKILL_ROOT/scripts/case_guard.py" prepare --input /input --work /app/work` once; read the original output_contract literally. Inspect the actual data and case-inventory, not just the dataset/title.
2. Write a short checklist of each requested numerical result, figure/units/statistical method, output path and contract field. Create an honest draft /app/output/result.json early with the actual case_id and exact required keys; mark not-computed fields as partial/unknown only where the actual schema allows. Do not substitute a generic report for required values.
3. Use one task-selected studio plan for independent operations and publication figures (see the compact [studio example](./references/studio-workflow.md)); only request operations needed by the task. Retain accepted outputs if another operation fails. For an unsupported analysis/plot, write and run a small editable task-specific script with source IDs, exact formula/SQL, output table, caption and actual PNG/SVG/PDF rather than merely describing the task.
4. Read the numeric results and rendered images. Independently reproduce a few numerical values against source rows; check each reported number, figure and unit, actual legend and sample counts, cleaning rules and exceptions. Use 85/175 mm defaults unless the task supplies exact dimensions; use explicit font_size_pt and real 300 dpi/vector output. Preserve source-linked analysis replay evidence and verified figures.
5. Populate the exact result.json with actual scientific conclusions and artifacts, not placeholders. Run `python "$SKILL_ROOT/scripts/case_guard.py" finalize /app/output/result.json --input /input --out /app/output --check-only`. Re-read the original case checklist, fix missing or unknown items with real evidence, and finalize. If runtime is limited, deliver verified partial results and honestly identify only unfinished operations.

For ordinary tabular work do not install Atomaestro, ECharts or optional crystal visualization; the statistical/plotting pathway is self-contained. Only select the native interactive inset route where real structure data are part of the task. Use installed dependencies before any pip installation.

## Choose one route

- Several statistics and figures from a table or SQLite database: read [batch studio](./references/studio-workflow.md); use [studio.py](./scripts/studio.py) with a single explicit task-selected plan. It preserves independently successful operations and figures, replays analysis from the original input, and reports artifact paths.
- Individual group summaries, frequency, correlation, OLS, PCA, or SQL: read [table workflow](./references/table-workflow.md); use [analyze_table.py](./scripts/analyze_table.py).
- One static or interactive scientific plot: read [chart selection](./references/analysis.md) and [plot runtime](./references/runtime.md); use [plot_audit.py](./scripts/plot_audit.py).
- Multi-panel quantitative figure: read [publication panels](./references/panels.md), then compose independently verified charts.
- Compose a chart with a real crystal/atomistic structure: read [structure composition](./references/structure-composition.md); use [compose_structure.py](./scripts/compose_structure.py). Atomaestro supplies the native 3D view and ECharts supplies an editable data chart. Export static PNG/SVG plus an interaction/representation recipe. Do not add decorative structures to unrelated tabular tasks.
- If the task supplies a machine-readable case and output contract, read [case contract](./references/case-contract.md) before starting; use [case_guard.py](./scripts/case_guard.py) to inspect the actual case and validate final output paths.

Use the absolute script path under SKILL_ROOT from the task working directory, or run the documented relative commands from the Skill directory. Plan source paths resolve relative to the plan file. Use actual input and output paths. Use the already installed scientific Python stack when available; for missing table dependencies install from [requirements.txt](./requirements.txt). Install the optional structural runtime only for real structure composition. The public Atomaestro runtime is also discoverable via `mat-vis skills list --json`.

## Verification

Always read [verification](./references/verification.md) before delivery. Preserve actual analysis, figure, caption, editable scripts, source row mapping, exclusions, units, and requested numerical conclusions. Inspect the actual figures visually. Do not claim scientific correctness simply because files are parseable or hashes match. The [validation](./references/validation.md) records synthetic checks; it is not a claim about arbitrary datasets.

For a standalone structural drawing use the existing `visualize-materials` skill instead. This skill is the composition and tabular-evidence route, not a replacement for native atomistic rendering.
