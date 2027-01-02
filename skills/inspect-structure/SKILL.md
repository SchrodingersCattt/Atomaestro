---
name: inspect-structure
description: "Use first to diagnose an atomistic structure without rendering it. Teaches mat-vis inspect. Routes terminal JSONL sessions to inspect-structure-tui."
---

# Inspect a structure

Use the public `mat-vis inspect` command for bounded source and structure
metadata. Do not start Dash, the TUI, or a private loader merely to discover
counts. For custom Python automation, use only `mat_viewer.load_structure`.

```bash
mat-vis inspect INPUT --json
```

The payload schema is `mattervis.inspect/v1`. Record the fields that are
actually present:

- `source.path`, `source.sha256`, `source.input_format`, `source.frame`,
  and `source.total_frames`;
- `structure.site_records` and `structure.bond_records` (MolCrysKit public
  record counts, or `null` when those records are unavailable);
- `structure.parsed_atoms` (raw parsed atom count) and
  `structure.displayed_atoms` (current scene draw-atom count);
- `structure.fragments`;
- `structure.has_disorder`, `structure.has_lattice`, `structure.pbc`,
  `structure.synthetic_cell`, and `structure.periodic`;
- `warnings`, a flat list of strings. This command has no typed warning
  taxonomy.

The command does not report major or minor occupancy counts, formulas or
species, or a separate asymmetric-unit versus symmetry-expanded pair beyond
the keys above. `--input-format`, `--type-map`, and `--frame` match the
render/TUI loaders. Negative `--frame` indices are allowed.

For per-atom field discovery without building a render scene:

```bash
mat-vis inspect INPUT --properties --json
```

The payload schema is `mattervis.atom-property-catalog/v1`. When the next
step is a colored figure, read
`skills/visualize-materials/references/atom-property-coloring.md`.

If display mode or formal-figure style still has to be chosen after this
diagnosis, read
`skills/visualize-materials/references/diagnose-and-select.md`.

For an interactive terminal JSONL perception session, use the
`inspect-structure-tui` skill. For structural commits, use
`operate-structure`. For validation, contacts, coordination or chemistry, use
`analyze-structure`. For drawings, use `visualize-materials`.
