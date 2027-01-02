---
name: analyze-structure
description: "Use when a question about a crystal or molecule needs a measured answer from Atomaestro: validation, contacts, coordination networks, chemistry, disorder candidates, comparisons, or constructed structures."
---

# Analyze a structure

Use `mat-vis science` for scientific answers and constructions. Each run
reads a file, leaves it unchanged, and reports the source hash, the resolved
criteria, and the MolCrysKit version with the result. Do not compute
contacts, coordination, or chemistry from coordinates yourself.

## The loop

```bash
mat-vis science list
mat-vis science describe polyhedron_network
mat-vis science polyhedron_network structure.cif \
  --params-json '{"central":"NH4","ligand":"ClO4"}' --report network.json --brief
mat-vis science polyhedron_network structure.cif \
  --params-json '{"central":"NH4","ligand":"ClO4"}' --select data.networks.0.components.*.rank
```

1. `science list` prints one line for each capability with its required
   parameters. Do not print `science list --json` into your context. It holds
   every schema and is about 400 kB.
2. `science describe NAME` prints the parameter and result schema of one
   capability.
3. Run with `--brief`. A complete report repeats every site and can exceed
   1 MB. The brief keeps the status, the warnings and the first entry of each
   long list, and gives the `select` path of what it left out.
4. Read the rest with `--select PATH`. List entries are numbered from 0, and
   `*` maps over a list, as in `data.contacts.*.id`.

`--report FILE` writes the complete JSON, which you can read again without
another run. `-o RESULT.zip` exports the manifest with its companion files,
including any constructed structure. Use `--params-file` for long parameters
and `--target` for the second structure of a comparison.

## Read the status first

- `reported` and `constructed` mean that the run finished. They do not mean
  that the structure passed. For `validate`, read `data.status` and
  `data.checks`.
- `rejected`, `indeterminate` and `failure` also exit with code 0 and print a
  report. Give the recorded reason. Do not retry with looser criteria unless
  the user asks for them.
- A `skipped` check was not evaluated. Do not count it as passed.
- Exit code 2 means that the request was wrong. The message names the
  parameter to correct.

## Find site identifiers

Parameters such as `sites` and `site_ids` take identifiers of the form
`atom~m0:a0`, not CIF labels. Look them up in the same file that you will
pass to the next command, because a constructed structure is renumbered:

```bash
mat-vis science structure_inventory structure.cif --select data.molecules.*.formula
mat-vis science structure_inventory structure.cif --select data.molecules.0.sites
```

## Common questions

| Question | Capability |
|---|---|
| Is this structure sound? | `validate`, with `reference_formula` when the composition is known |
| Did my edit keep the molecules intact? | `validate_against` with `--target` |
| Which hydrogen bonds, halogen bonds or ring contacts are there? | `interactions` |
| What surrounds this ion, and how do the shells connect? | `polyhedron_network` |
| What are the charges, rings and stereocenters? | `chemistry` |
| How do two structures differ? | `compare_structures` with `--target` |
| Which ordered structures does this disorder allow? | `disorder_candidates` |

## Disordered input

A disordered CIF lists sites that cannot all be occupied, so resolve it before
any analysis that counts atoms or contacts. Then validate the result against
the known formula before you use it:

```bash
mat-vis operate disorder-candidates disordered.cif --method optimal --count 1 --brief
mat-vis operate disorder-candidates disordered.cif --method optimal --count 1 \
  --select-realization REALIZATION_ID -o ordered.zip
mat-vis science validate structure.cif --params-json '{"reference_formula":"FORMULA"}' --brief
```

`ordered.zip` holds `structure.cif` and `provenance.json`. Reading that CIF
still warns about disorder "(0 atoms with occupancy < 1.0)", because it keeps
the original disorder labels. The structure is ordered. An
`IncompleteRealization` warning means that the listed structures lost atoms
and were dropped.

## Report the answer

Give the value, the capability, the criteria that decided it, and the source
hash. Keep the report file so that the user can check it. For a drawing of the
result, use the `visualize-materials` skill. To commit a structural change, use
the `operate-structure` skill.
