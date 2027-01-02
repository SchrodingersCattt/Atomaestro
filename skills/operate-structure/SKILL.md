---
name: operate-structure
description: "Use when committing a structural operation with Atomaestro, such as a supercell, slab, translation, rotation, or hydrogen addition."
---

# Operate on a structure

Use `mat-vis operate` to commit a structural change and write a CIF. This
is not a display repeat. `tui --repeat` and viewer `supercell` shorthand
only change what is shown.

The input is a CIF. Other formats are not accepted by this command.
`operate supercell` and `operate operate-supercell` are rejected; the
lattice command is `build-supercell`.

```bash
mat-vis operate build-supercell structure.cif --a 2 --b 3 --c 1 -o supercell.cif --json
```

`build-supercell` requires three positive integers `--a`, `--b`, and `--c`.
A nondiagonal matrix is rejected. `--preview` builds a candidate and does
not write a new revision or `--output`. `-o/--output` writes the committed
structure as CIF only when the status is `committed`. `--request-id` and
`--property-policy` (a JSON object) are optional. `--params-json` is a JSON
object of operation parameters; `--a`/`--b`/`--c`, `--miller`, `--layers`,
and `--vacuum` are merged into that object when present.

Implemented commands (hyphenated on the CLI, underscore in Python):

`build-supercell`, `build-slab`, `insert-molecule`, `delete-sites`,
`replace-species`, `translate-atom`, `translate-molecule`,
`rotate-molecule`, `rotate-fragment`, `reperceive-bonds`, `add-hydrogens`,
`remove-solvent`, `materialize-selection`, `commit-disorder-candidate`.

```bash
mat-vis operate rotate-molecule structure.cif \
  --params-json '{"sites":["atom~m0:a0"],"axis":[0,0,1],"angle":90}' --preview --json
mat-vis operate rotate-fragment structure.cif \
  --params-json '{"sites":["atom~m0:a0","atom~m0:a3"],"angle":60,"moving_side":"j"}' --preview --json
mat-vis operate translate-atom structure.cif \
  --params-json '{"sites":["atom~m0:a0"],"vector":[0.25,0,0]}' --preview --json
mat-vis operate translate-molecule structure.cif \
  --params-json '{"sites":["atom~m0:a0"],"vector":[0.25,0,0]}' --preview --json
mat-vis operate reperceive-bonds structure.cif \
  --params-json '{"bond_scale":1.0}' --preview --json
```

`sites` takes identifiers of the form `atom~m0:a0`, not CIF labels. Read them
from the same file first, and read the parameters of any command in the list
with `science describe` and its underscore name:

```bash
mat-vis science structure_inventory structure.cif --select data.molecules.0.sites
mat-vis science describe rotate_fragment
```

`--json` prints a mapping row for every site. Use `--brief` to keep the status
and counts, and `--select PATH` to read one field.

`rotate-molecule` takes `sites`, a 3-vector `axis`, and `angle` in degrees.
`rotate-fragment` takes two ordered `sites` and `angle`; it does not take
`axis`. Do not invent a command name that is not in the list above.

For the in-process Python session and the HTTP/WebSocket operate routes,
see `docs/agents/effects_api.md`. For drawings of the result, use
`visualize-materials`. For diagnosis without a commit, use
`inspect-structure`. To check a committed structure, run `validate` as the
`analyze-structure` skill describes.
