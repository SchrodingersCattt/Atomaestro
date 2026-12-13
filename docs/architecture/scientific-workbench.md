# Scientific workbench

Atomaestro uses the same MolCrysKit site records, bond records and disorder
classification when a scientist opens a CIF in Dash, renders it from the CLI,
or supplies it through the Python API. A source site and one of its displayed
periodic images have separate identities. Bond records retain the signed
lattice displacement of the right endpoint.

MolCrysKit 0.9.0 gaps stay in `mat_viewer/mck_compat`, with the pin and the
condition that deletes each helper. Comparison and geometric paths share
`structure.correspondence` for explicit maps, fingerprint or CF0 lineage, and
a unique element-labelled graph match.

Disorder generation has one implementation, `operations.disorder_ensemble`.
The effect session registers sibling previews from that generator. Replica
assembly uses the same generator, or reloads a constructed
`disorder_candidates` archive when `ensemble_artifact_id` is set. The Dash
resolve panel and the scientific drawer can both stay on screen. They do
not keep separate generators, and the drawer assignment replays the open
archive. A stochastic workbench run resolves its effective recipe before the
adapter executes. The manifest retains both the request and the chosen seed.
Archive-backed assembly reuses the frozen member IDs and validates the source
fingerprint and effective recipe. V1 disorder archives supply the recorded
seed from their scientific report.

CPU panels, path movies, and figure packages are
`workbench.artifact_projection`. The Dash module supplies scene context
and the process fingerprint. The benchmark imports the projection module.

Scene context lists the viewport selection as source sites. A selected
molecule or disorder PART (a double-click) contributes every member atom of
that displayed instance, each with its source `site_id`, `molecule_index` and
periodic image, tagged with the parent's `parent_id`. Display visibility does
not change the composition: hydrogens hidden by the display options, or atoms
hidden by the minor-only filter, are still members. Membership is the loader's MolCrysKit
molecule assignment (`render.picking.atom_parent_targets`), the same one the
selection and style layers use, so a molecule selection and a selection of its
atoms give the workbench the same sites. A site selected twice is listed once.
The page script keeps form state; job HTTP, revision addresses, and the
in-flight job map are separate client modules.

The workbench reads immutable scientific revisions from `EffectSession`.
A capability declares its inputs, parameter schema, upstream dependencies and
result kind. An external client can discover these contracts at
`GET /api/v2/science/capabilities`. Workers run the MolCrysKit calculation
on detached inputs. They check the scientific revisions when the job starts
and again before publishing its output.

| User action | Scientific evidence | Effect on the current revision |
|---|---|---|
| Inspect or validate | A report tied to its exact inputs and criteria | Retains the source |
| Enable, filter or hide a contact layer | A Scene binding to an existing report | Retains the source and cached report |
| Preview alternatives | Separate structures with provenance and mappings | Retains the parent |
| Compare source and candidate | A common camera or a scientific correspondence report | Retains both inputs |
| Commit a selected candidate | A new revision with its parent, request and fingerprint | Advances once |
| Export | CIF and provenance, or an artifact archive with its scientific companions | Reads the selected result |

Every selectable structure binds one lineage edge per output site before
archive publication and again at candidate staging. The effect session
derives property indices from the source revision's site IDs. A periodic
copy or symmetry mate carries its own lattice image and Cartesian transform
through preview, commit and session reload.

## Review a disorder ensemble

The synthetic cation below has two refined orientations in the same cell.
The six green chlorine sites give a common visual reference. Both panels
use the parent camera, projection, center and scale. Only the positions
retained by the selected MolCrysKit realization change.

![Two ordered realizations displayed side by side with the same camera](../images/scientific-disorder-comparison.png)

`mat-vis operate disorder-candidates tests/fixtures/synthetic_disordered_cation.cif --count 2 --json`
lists the realization IDs. Pass a returned ID to `--select-realization` and
write the result with `-o selected.zip`. The ZIP contains a P1 CIF and the
revision's provenance. The GUI and REST tests open the archive and compare
its actual CIF bytes and source checksum.
MolCrysKit 0.9.0 reports the missing hydrogens in both the synthetic input
and its selected realization. Its hard-clash, intermolecular-clash,
isolated-atom, formula-consistency and bond-distance checks pass for both.
The candidate export retains the construction result and its provenance.

## Scientific records and clients

Session revisions, native members, and artifact structure records share
`CrystalCodec` (`atomaestro.crystal/v1`). The loader reads native files
through that codec and does not import the workbench. A scientific job is
queued, run, staged, then published. Staging writes a private immutable ZIP.
Publication adds its summary and optional reusable report recipe in one
SQLite transaction under the job's cancellation lock. A successful commit
makes the blob accessible to catalog, manifest, download and member routes.
Cancelled or failed jobs can leave private blobs shared with other jobs.
A successful retry publishes the same content once. Existing flat v1
repositories retain their ZIPs and acquire catalog rows on the first write.
Comparison images and path movies have a dedicated worker.

The archive manifest identifies each input revision, its scientific
fingerprint, the installed MolCrysKit version, accepted parameters, the
capability `input_kind` and `output_kind`, a qualified result status and
companion checksums. `reported` and `constructed` results match the
capability data model. Each remaining status has a separate evidence schema.
A change to a scientific algorithm or result contract increments its
capability version. A descriptor that reads an older result shape declares
its version-specific model. Readers retain the original archive ID and bytes.
The scientific identifier excludes the producing app build. The immutable
blob's full manifest seal includes that build and the companion digests. The
report cache is scoped to the exact build so an unversioned development change
also recomputes its science. A source CIF digest identifies the
uploaded bytes. The distinct scientific fingerprint allows clients to compare
the same scientific result after a file rename. Structural output members
retain the native model alongside the crystallographic projection.

The supported surfaces and their examples are documented in the
[scientific API](../agents/scientific_workbench.md), the
[Dash workbench](../agents/scientific_workbench_gui.md), the
[analysis reports](../agents/scientific_analysis.md), and the
[CLI reference](../cli.md).

`scientific_io` runs the requested writer and reader before export. The
P−1 test structure contains eight sites, isotopically labelled carbon,
known neutral and unknown formal charges, anisotropic displacement
parameters, disorder groups and a cross-boundary C–O bond. Its native
archive restores the scientific fingerprint in an empty session. True-ASU,
P1, ExtXYZ, POSCAR and XYZ exports report the fields each projection
preserves or loses. Strict export refuses a requested projection when the
readback loses required evidence. See the [file fidelity reference](../agents/scientific_io.md).

## Reference workflows

The [acceptance matrix](../qa/scientific-workbench.md) maps these workflows
to their tests and identifies which selections, outputs and client actions
still need verification.

| Workflow | Reproducible fixture and observation |
|---|---|
| Intermolecular interactions | `scientific_contacts.cif` gives a 1.84 Å H···O contact across the a boundary and parallel rings 3.4 Å apart. Selecting a participant returns its source ID and integer image. Hiding the bound layer keeps the same analysis artifact. |
| Coordination networks | `scientific_polyhedron_network.cif` with Na centers, Cl ligands and a 5.1 Å cutoff gives a corner-sharing network with translation rank 3. Tests also cover edge, verified face, partial occupancy and conditional networks. |
| Disorder | `synthetic_disordered_cation.cif` yields selectable orientations. GUI and REST produce the same selected structure. A 2 × 1 × 1 assembly uses the explicitly chosen realization at each translated cell. |
| Carving and surfaces | `scientific_construction.cif` contains eight sites. Carving removes one complete three-site water across the boundary, leaving five periodic sites. The two (001) terminations each contain ten sites. Commit selects one termination and undo returns to the remainder. |
| Counterfactuals | `scientific_cf0_parent.cif` and `scientific_cf0_replacement.cif` perform a mapped water-to-ammonia replacement. The output has one more H, one more N, one fewer O and one fewer cross-boundary hydrogen bond. The CF0 partners retain the two mapped hydrogen identities. |
| Geometric paths | The endpoint CIFs `scientific_path_start.cif` and `scientific_path_end.cif` have different atom orders and cross the a boundary. MolCrysKit maps the three sites to target indices 1, 2 and 0. The five frames span λ = 0 to 1. Each frame retains its unwrapped coordinates, mapping and checks in a separately readable ExtXYZ member. |
| Agent and open frontend | An independent REST client creates and binds a report while Dash is open. The displayed page receives the new result. Binding a background Scene preserves the active tab. |

The scientific fixtures live under `tests/fixtures/`. Compare the direct
MolCrysKit oracle and workbench results in the
[analysis tests](../../tests/contracts/test_scientific_reports.py),
[construction tests](../../tests/contracts/test_scientific_construction.py)
and [CF0 tests](../../tests/contracts/test_scientific_counterfactual.py).
The [path tests](../../tests/contracts/test_scientific_paths.py)
read back the P1 and ExtXYZ coordinates and verify the endpoints, including
the target lattice image. Conformer, variable-cell, reactive and symmetry
cases retain their separate methods and refusal diagnostics.
The [disorder browser test](../../tests/app/test_disorder_candidates_browser.py)
checks both SHA-256 values against the actual download.

The contact view below shows the two water molecules on opposite sides of
the a boundary. Selecting the report row draws the 1.84 Å contact from HW1
to the `[1, 0, 0]` image of OW2. The instance labels and the camera are
part of the figure evidence. The same view exports as PNG, SVG or PDF.

![Labelled donor HW1 and acceptor OW2 connected by their cross-boundary hydrogen bond](../images/scientific-periodic-hbond.png)

## Forward models and periodic graphs

The P−1 carbonyl recipe writes two asymmetric-unit sites or four expanded
P1 sites. Both representations regenerate the same four positions. At the
inversion center, the statistical model retains the two half-occupancy oxygen
orientations and its companion data. Selecting one orientation produces an
ordered two-site structure.

A periodic graph uses a paired structure and graph sidecar. The skew-cell
fixture has two chains with winding `[1, 0, 0]`. Import and export retain
the exact bytes, including line endings. Frame coordinates, graph edges
and the winding are tested separately. See the [forward construction and
periodic graph reference](../agents/scientific_construction_models.md).

## Reproduce the performance measurements

The [recorded run](scientific-workbench-benchmark.json) used Python 3.12.8,
MolCrysKit 0.9.0 and one BLAS thread on Windows. Replicating the same contact
fixture increased the scientific input from 30 to 810 sites.

| Sites | First interaction report (s) | Reuse of saved report (s) | First-run peak traced Python allocations (MiB) |
|---:|---:|---:|---:|
| 30 | 0.216 | 0.006 | 1.20 |
| 240 | 7.147 | 0.013 | 5.60 |
| 810 | 57.094 | 0.037 | 16.03 |

The repeated requests returned the original artifact and file. For the
9-frame and 65-frame paths, selecting the midpoint read only
`frames/0004.extxyz` or `frames/0032.extxyz`, respectively. The record
includes the source and output checksums, peak allocations and exact build.

```sh
python scripts/benchmark_scientific_workbench.py \
  --source tests/fixtures/scientific_contacts.cif --scales 1 2 3 \
  --path tests/fixtures/scientific_path_start.cif tests/fixtures/scientific_path_end.cif \
  --frame-counts 9 65 -o benchmark.json
```
