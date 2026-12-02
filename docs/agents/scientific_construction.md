# Structural construction and editing

Run these capabilities through `mat-vis science`, the scientific workbench
panel, or `POST /api/v2/science/jobs`. The source is an explicit scientific
revision. A replacement identifies a second revision. The workbench records
the coordinates, parent fingerprint, parameters, installed MolCrysKit version
and scientific warnings in the result archive.

| Capability | Selection and result |
|---|---|
| `disorder_candidates` | Archive the same realizations as the live disorder explorer. Every member records its stable realization ID, source-site mapping, effective seed and integrity checks. The report gives requested, actual and unique counts. |
| `carve_cluster` | A stable `seed_site_id` selects a coordination cluster. Choose `bond_shells` for ligand-complete traversal or `rcut` with an Å cutoff for the radial diagnostic. Supply pairs of stable IDs for explicit C–C cuts. The native structure retains the source IDs of kept atoms. Caps have separate IDs. The archive includes MolCrysKit's XYZ and freeze/cap sidecar plus its convention note. |
| `carve_nanocluster` | Select complete `molecule` or `unit_cell` units by implicit shape. The result has three nonperiodic axes. Specify a shape centre using a site ID with an optional integer periodic image, Cartesian Å or fractional coordinates. |
| `carve_void` | Returns the periodic remainder and the removed molecules as separately labelled members. MCK uses topology-aware species IDs, `target_spec`, optional charges, and either an inside/cover boundary rule or a fixed number of stoichiometric units. |
| `surface_terminations` | Supply `miller`, layers or minimum thickness, vacuum and a selection of `all`, `tasker_preferred` or `by_index`. Each member reports the shift, top-layer signature, surface basis, Tasker classification, source of charges and cell integrity. Select a single member for commit. |
| `reorient_crystal` | Align the MCK Miller plane normal with the chosen Cartesian axis and retain the row rotation, lattice basis, surface area, layer spacing and bond images. |
| `transform_cell` | Supply either `new_lattice` in Å or a row-basis `matrix` with `new_lattice = matrix @ old_lattice`. `rigid_molecule` translates molecules with their internal Cartesian geometry preserved. `affine` applies homogeneous strain. The integrity report compares the result to its parent. |
| `generate_vacancy` | Supply a species/count map and a site identifying the seed molecule, or a reproducible random seed. Both sides of the partition retain source IDs. |
| `replace_molecule` | `site_id` selects a host molecule, `target_site_id` selects a donor in the other revision. MCK aligns their COMs or centroids. A clash in this declared pose returns a refusal. New site IDs are linked to the donor in `replacement_mapping`. |
| `assemble_replica_supercell` | Supply a three-integer `scaling`, the disorder generation recipe, and exactly one `realization_id` per cell. The list varies fastest along c, then b, then a. The result records the chosen IDs, integer cell translations, kept sites and MCK provenance. Set `ensemble_artifact_id` to a constructed `disorder_candidates` archive from the same source fingerprint and recipe to replay those realizations instead of generating them again. |

Shapes include spheres, boxes, ellipsoids, arbitrarily oriented cylinders,
through-cell cylinders and BFDH shapes. Use `mat-vis science list --json`
for their fields and units. A finite-molecule operation refuses a source
that MolCrysKit classifies as a periodic network. Coordination clusters can
carry explicit boundary cuts and hydrogen caps. Geometry and closure claims
are limited to the integrity checks reported for the member.

## Inspect a cut and compare two terminations

The fixture `tests/fixtures/scientific_construction.cif` contains H₂O and N₂
layers. A water molecule crosses the a face. Submit this request to
`carve_void` or pass it to the CLI using `--params-file`.

```json
{
  "shape": {"kind": "sphere", "radius": 2.0},
  "center_frac": [0.97, 0.2, 0.15],
  "target_spec": {"H2O_1": 1}
}
```

The two members contain five retained sites and three removed sites.
Inspect either one using the artifact preview endpoint. Explicitly commit
member 0 to use its periodic remainder as the input revision for
`surface_terminations`.

```json
{
  "miller": [0, 0, 1], "layers": 2, "vacuum": 8.0, "selection": "all",
  "mol_charge_map": {"H2O": 0, "N2": 0}
}
```

The two candidates expose different H₂O and N₂ top-layer signatures.
Each contains ten sites and retains whole molecules. Read the shift,
surface basis and integrity checks in `data.members`. Commit the selected
output to advance one revision, download its P1 CIF with native evidence,
or undo the commit to return to the remainder.

## Assemble selected disorder realizations

Use the IDs listed by `mat-vis operate disorder-candidates` or the live
candidate browser. A stored ensemble records the requested and effective generation parameters.
For a random ensemble the effective seed is chosen before the generator runs.
Pass its `artifact_id` as `ensemble_artifact_id` to reuse those exact members
and infer the generation options. To regenerate instead, pass the same method,
requested count, effective seed, coupling and assembly policy to
`assemble_replica_supercell`. For a 2 × 1 × 1 cell,
use `"scaling":[2,1,1]` and a two-item `realization_ids` array. The
workbench verifies both IDs against this exact source before constructing.
A stale ID, incompatible upstream replica schema, or missing random seed
produces a scientific refusal or parameter validation error.

Interactive construction accepts up to 2,000 source sites and 50,000
generated sites. Shape requests are bounded before scanning periodic
images. Slab requests are bounded by selected layers and candidate count.
The default surface limit is 16 members and can be raised to 32. If a set
exceeds the limit, choose explicit termination indices. An unsuccessful
construction produces no selectable structure and leaves the revision intact.
