# Case contract adapter

When a task supplies case.json and task.md, identify its actual input and output directories and contract. Open both files before analyzing. Do not assume field names from examples, require unknown fields, or fabricate prepared results. In a Playground execution, use its supplied input directory (/input), working directory (/app/work), final output directory (/app/output), and installed Skill directory as the script root.

From the directory containing SKILL.md, run:

```sh
python scripts/case_guard.py prepare --input /input --work /app/work
```

Read case-inventory.json and the actual task. Draft the exact result.json with case_id and all original required fields early; mark real partial/unknown status, update with computed values, and use output-root relative artifact paths. Select only task-requested analysis and figure routes. A generic audit or studio report is evidence, not a substitute for the required scientific result.

```sh
python scripts/case_guard.py finalize /app/output/result.json --input /input --out /app/output --check-only
```

Correct missing keys and missing, empty or malformed referenced outputs. Check every actual requested conclusion, explicit source, uncertainty, cleaning/query record, figure, and editable artifact. If the contract parser flags manual review, inspect original contract directly. For genuinely ambiguous formats, supply repeated --required-key arguments only for fields actually confirmed mandatory in the original task. Never use this to omit an explicit schema requirement. Preserve honest partial deliverables if an operation fails; do not invent software state, numerical values, or conclusions. Model, source/case versions, and benchmark outcomes must come from the actual run. The bundled examples are synthetic formatting exercises or public illustrative structure data, not official case outputs.
