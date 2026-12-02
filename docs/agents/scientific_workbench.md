# Scientific workbench

Each scientific request names an immutable source revision. A comparison or
path also names a target revision. A result can be inspected and exported
after its Scene closes.

| Action | REST v2 route |
|---|---|
| Discover parameter schemas, output kinds and required MolCrysKit APIs | `GET /science/capabilities` |
| Submit work | `POST /science/jobs` |
| Inspect or cancel a job | `GET` or `DELETE /science/jobs/<job_id>` |
| See queued, running, published, failed and cancelled scientific requests | `GET /science/jobs` |
| Read an artifact | `GET /science/artifacts/<artifact_id>` |
| List saved evidence independently of jobs and open Scenes | `GET /science/artifacts?limit=20`; pass the returned `next_cursor` as `before` for the next page |
| Bind a report to the source Scene and show all segments or one contact | `POST /science/artifacts/<artifact_id>/bind` with the explicit Scene, structure and revision, optional `contact_id` and `visible` |
| Retrieve one named archive member | `GET /science/artifacts/<artifact_id>/members/<name>` |
| Download manifest and companions | `GET /science/artifacts/<artifact_id>/export` |
| Stage one structure from a result | `POST /science/artifacts/<artifact_id>/preview` with an integer `index` |
| Commit a staged result | `POST /operate/commit` with its `candidate_id`, `scene_id` and `expected_revision` |

For example, submit `{"capability":"composition","scene_id":"scene-a","structure_id":"sample","expected_revision":1,"parameters":{}}`.
For a second input provide `target_scene_id`, `target_structure_id` and
`target_revision`. Poll the returned job ID. Its phase moves `queued → running → staged →
published`. A published job reports `status: ready` and contains a manifest
with typed result kind, status, scientific parameters, source revisions and
fingerprints, MolCrysKit version, evidence, warnings and SHA-256 for each
companion file. Cancel after the archive has been content-addressed does not
publish the job and does not delete that archive. Science calculations and
GUI views or movies use separate single-worker pools, so a long calculation
does not block a comparison image. Failed and cancelled jobs leave scientific
revisions intact.
The artifact and cache identity also include the Atomaestro build version,
the source commit when available, and the capability version.
For precommit validation or comparison, supply a retained `source_candidate_id`
or `target_candidate_id` alongside its parent Scene and revision. The manifest
records whether the input was a candidate and verifies its sealed fingerprint.
Successful results include a native `inputs/N.json` companion for each
scientific operand. Candidate descriptors also retain an originating artifact
ID and member index where applicable. A client can restore these inputs after
the original Scene closes. See the [scientific I/O and fidelity guide](scientific_io.md).

ZIP archives use the `atomaestro.scientific-artifact/v1` manifest and have a
64 MiB uncompressed limit. The manifest status is one of `reported`,
`constructed`, `rejected`, `indeterminate`, or `failure`. `reported` and
`constructed` data must match the capability `data_model`. The other three
statuses must match that model when the payload is one of its reports, or
the strict schema for that status. A free-form object is not stored.
`kind` is the capability `output_kind`, and `input_kind` is the declared
operand (`Structure`, `PeriodicBundle`, `ConstructionRequest`, or
`StatisticalDisorderModel`). Both are checked for every status.
`ConstructionRequest` and `PeriodicBundle` do not take a structure revision.
Structure outputs with a full-rank cell include a CIF projection and
native crystal records for site identity, PBC, connectivity and metadata.
The JSON manifest identifies both. Paths and periodic graphs can include
additional companions. Use the whole archive to transfer a scientific result.

Scientific edits such as `build_supercell`, `build_slab`, `replace_species`
and `rotate_fragment` produce selectable structure artifacts. The native
member preserves missing values in refinements and records their locations
in `nonfinite`. Its CIF companion records the P1 geometry. Access the archive
member by name or pass its index to preview. Analysis can compare explicit
historical revisions. A running job checks whether either input's history
advanced while it was queued or executing, and a commit requires its
original parent to remain current.

From Python, construct `ScientificWorkbench(session, directory)` from
`mat_viewer.workbench.service`. Call `run(name, source_ref, parameters,
target_ref=...)` for an artifact, then optionally `preview(artifact_id, index)`
and `session.commit_candidate(...)` for a structural result. The same archived
artifact is readable across sessions. Staging also checks the parent fingerprint.

## Measure report replay and path-frame inspection

Run `python scripts/benchmark_scientific_workbench.py --source sample.cif --scales 1 2 -o observations.json`
in a checkout. Each scale starts with a fresh artifact directory. The report records
site count, source SHA-256, scientific fingerprint, MolCrysKit version, archive
size, wall time, and the peak number of bytes tracked by Python's allocator.
The second call uses the same request and checks whether it reused the output
archive. Run under the same thread settings when comparing hosts or revisions.

For fixed-cell path results add `--path start.cif end.cif --frame-counts 9 65`.
This measures generation separately from reading and rendering the middle
frame. With the Dash scientific-view adapter installed, the measurement
checks that the preview reads exactly one path-frame member and records the
PNG checksum. Unavailable optional capabilities are identified in the output.
The figures describe this run and its inputs. No timing threshold is implied.
