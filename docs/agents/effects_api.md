# Scientific effects API

Atomaestro separates three effects:

| Effect | Contract | Writes |
|---|---|---|
| Display | `(structure, view, request) -> (structure, view')` | view state only |
| Analysis | `(structure, query) -> AnalysisResult` | analysis results only |
| Operate | `(structure, command) -> candidate -> commit -> structure'` | a new structure revision |

The legacy `supercell` field and `/api/v2/transforms` `repeat` draw periodic
copies. `build_supercell` is the structural command. Do not send
`operate supercell`. The structural operation replicates each source bond,
including its role and signed periodic image, through the supercell lattice.
The result preserves the source edge vectors and periodic connectivity rank.
Returned site mappings retain the source site ID and tile of every output site.

## Python

```python
from mat_viewer.effects import EffectSession

session = EffectSession()
ref = session.register(crystal, structure_id="urea")
result = session.operate(
    "build_supercell",
    {"a": 2, "b": 2, "c": 1},
    structure_id=ref.id,
    expected_revision=ref.revision,
    request_id="req-1",
)
snapshot = session.snapshot(result.output_ref)
```

`expected_revision` must match the current revision. A candidate built
against an older revision is rejected and does not change history.
Duplicate scenes share that structure id. The Dash Commit button passes
the visible scene's revision. The check and the session save share the
file lock on `.local/effect-session.json`. That lock is the transaction
when two processes share the file: the process adopts committed frames
that are already ahead of its memory, then checks `expected_revision`.
A stale revision raises `RevisionConflict` and does not write the file.
A later flush of an older in-memory session adopts the newer file
instead of replacing it. The committing page receives
`{operation, source_scene_id, result_scene_id, revision, generation}`
and selects `result_scene_id` only after the scene catalog lists it.
A conflict sends no focus payload. Other open pages keep their tab.
Revision numbers are monotonic for a structure frame. Undo does not
make the next commit reuse a retired number, so two scientific
structures never share one `StructureRef`.

Repeating `request_id` with the same canonical command, parameters, and
property policy returns the recorded commit and leaves the current
revision where it is. The same id with a different payload is rejected.
A retry does not rewind the pointer to the older output.

Session files keep crystal metadata, formula moiety, the
`image_shift` site array, and each molecule's neighbor-list edges. A
periodic contact that the saved coordinates do not reproduce on their
own is restored from those edges. A field the file cannot represent
raises instead of being replaced.

The same session implements `build_slab`, `insert_molecule`,
`delete_sites`, `replace_species`, `add_hydrogens`, `remove_solvent`,
`materialize_selection`, and `commit_disorder_candidate`.
`translate_atom` and `translate_molecule` take source site IDs in `sites`
and a Cartesian `vector` in Å:

```json
{"sites": ["site-1"], "vector": [0.25, 0.0, 0.0]}
```

`rotate_molecule` takes source site IDs, a Cartesian `axis` with three
components, `angle` in degrees, and an optional `center` of `com` or
`centroid`:

```json
{"sites": ["site-1"], "axis": [0, 0, 1], "angle": 90, "center": "com"}
```

`rotate_fragment` does not take `axis`. The directed bond is the two
ordered source sites, from the first site toward the second. `angle` is in
degrees and `moving_side` is `j` (default) or `i`:

```json
{"sites": ["site-2", "site-3"], "angle": 60, "moving_side": "j"}
```

These geometric edits preserve the input bond graph and do not relax the
structure. On the moved atoms, per-atom `u_cart` and a `transform` policy
for `adp` become `R U R^T`. A `transform` policy for `forces` or
`velocities` rotates those Cartesian vectors. `copy` keeps the stored
numbers only when each output site `i` comes from input site `i`. A
rearrangement that preserves the atom count is rejected, because copying
the array in that order would assign values to the wrong sites. The fixed
side of a fragment rotation keeps its tensors and vectors. An atom on the
moving side is rotated with that fragment even when it lies on the bond
axis and its Cartesian position does not change. Translations do not
rotate vectors or tensors.

Every site in a new structure member has one ordered `lineage` entry.
Its `output_site_id` identifies the site at that position. The
`source_ref` and `source_site_id` identify its input revision and source
site, or are both null for a newly constructed site. `image_shift` is
the source lattice image. `cartesian_transform` applies to this
particular copy. Several copies can inherit the same force with
different Cartesian rotations.

Preview, candidate snapshot, commit and committed revision provenance
retain these edges. The public `mappings` rows and the source indices used
to propagate properties are derived from the edges. When an older member
also supplies mappings, indices or source-keyed rotations, each must agree
with the pinned input and output order. A legacy map-only member can be
replayed if every source and output can be resolved unambiguously. Earlier
committed sessions retain the provenance available when they were saved.

The candidate's `input` identifies the revision to which the commit will
apply. Its provenance records the scientific source revision separately
under `scientific_source`. A construction with no source can be staged at
an explicit destination without inheriting that destination's properties.

`reperceive_bonds` builds a revision-local candidate using `bond_scale` and an
optional list of `{ "elements": ["C", "O"], "distance_A": 1.7 }` thresholds.
It does not patch global configuration. Source site IDs are preserved.
Image shifts are rebased onto the unwrapped coordinates, and stored
`frac_x`, `frac_y`, and `frac_z` arrays are dropped because they describe
the previous unwrapping. Review the candidate bond graph and molecule
grouping, then commit the candidate explicitly before subsequent structural
operations. `session.candidate_snapshot(candidate_id)` returns that
read-only site, bond, molecule-index, and image-shift snapshot without
committing.

`delete_periodic_copy` runs supercell construction and one site deletion
as a single commit.

Site properties must be named in `property_policy`. Omitting a present
field rejects the operation. `drop` requires a reason.

Analysis queries are `composition`, `coordination`, and `distance`.
Distance requests must set `distance_mode` to `picked_image` or
`minimum_image`. Camera, color, and visibility keys are ignored.

## CLI

```bash
mat-vis operate build-supercell structure.cif --a 2 --b 3 --c 1 -o supercell.cif --json
```

## REST

`POST /api/v2/operate` requires `command`, `structure_id`, `scene_id`,
and `expected_revision`. It does not inherit the active tab or the
bundle's current revision. A missing target is HTTP 400. A structure
that does not match the scene, or a stale `expected_revision`, is HTTP
409. `request_id` is optional. Preview with `"preview": true`. The preview
body identifies the candidate and includes `candidate_snapshot_path`. It
does not include coordinates or bonds. Read those from
`GET /api/v2/operate/candidates/<candidate_id>` before
`POST /api/v2/operate/commit`. That route returns the candidate sites,
bonds, molecule indices, and image shifts and does not create a revision.
`ref` inside the snapshot is the input revision the candidate was built
from. A missing candidate is HTTP 404. A cancelled candidate is HTTP 400.
Cancel with `/operate/cancel`. Undo and redo are `/operate/undo` and
`/operate/redo`.

`GET /api/v2/operate/capabilities` lists the implemented commands.

Undo and redo accept an optional integer `expected_revision`. When it is
supplied, the displayed Scene and current saved cursor must both match the
requested revision. A stale request returns HTTP 409. Commits, undo and redo
advance a per-frame history generation, so a later flush from another viewer
preserves an undo even though it moved the cursor backwards. Existing session
files acquire this counter from their saved revision allocation clock.

A WebSocket intent `{"type": "operate", "payload": {...}}` calls the
same adapter. The view reducer does not treat that intent as a state patch.

## Identity

`StructureRef` is `(id, revision, frame_ref)`. A display image is not a
source site. Deleting one periodic copy requires `delete_periodic_copy`
or an explicit `build_supercell` followed by `delete_sites` on the
mapped output site. `materialize_selection` freezes explicit
site/image pairs into a `PBC=False` cluster and rejects provenance-free
ghosts. A periodic request must supply `cell` and `equivalences`; the
committed crystal then uses that cell and those PBC flags. A periodic
request without them is rejected and does not return a finite cluster.

## Disorder candidate sets

`EffectSession.preview_disorder_candidates(ref, *, method="enumerate", count=5, seed=None, coupled=False, independent_assemblies=False, property_policy=None)` returns `atomaestro.disorder-set/v1`. The input is a pinned scientific revision. Generation is `operations.disorder_ensemble.generate_realizations`; this method only registers the sibling previews. MolCrysKit generates the ensemble once from a private crystal copy. Each result is a sibling preview that can be inspected with `session.candidate_snapshot(candidate_id)` or drawn from `session.checkout_candidate(candidate_id)`. The workbench `disorder_candidates` archive and `assemble_replica_supercell` use that same generator. Assembly can instead reload a constructed archive through `ensemble_artifact_id`.

| Set field | Meaning |
|---|---|
| `input`, `input_fingerprint`, `source_sha256` | Parent StructureRef, scientific content fingerprint and original CIF byte digest when recorded at import. In-memory sources may have a null file digest. |
| `method`, `count`, `seed`, `coupled`, `independent_assemblies`, `molcryskit_version` | Generation parameters and installed engine version. Blank random seeds are generated once and returned for replay. The default MCK coupling and assembly flags are both false. |
| `candidates` | MCK return order. Each row has a zero-based `index`, `label`, `n_sites`, MCK `kept_indices`, stable `kept_site_ids`, a local `candidate_id` commit handle and the scientific `fingerprint`. |
| `realization_id`, `duplicate_of` (per row) | A digest of the input fingerprint and selected source site IDs. This identifies the same selection across independent submissions. Repeated samples point to the first local handle in `duplicate_of`. |
| `warnings` | Structured diagnostics. An ordered input or an isolated partial occupancy without competing sites returns an empty list of candidates with `NoExclusiveSites`. |
| `resolution` | `no_disorder`, `candidates`, `degraded`, or `failure`, as in the decision table below. An empty candidate list is ordered only when `resolution` is `no_disorder` (the `NoExclusiveSites` warning). A solver failure is `failure` and is not reported as an ordered structure. |

Generation first checks the installed MolCrysKit against the declared range `>=0.11.2,<0.12.0`. A missing, non-PEP 440, or out-of-range release raises `MolCrysKitCompatibilityError` before MolCrysKit runs; a job then ends `failed` with that `error_type`. An in-range release that the adapter tests have not verified adds an `UnverifiedMolCrysKit` warning. A realization whose MolCrysKit composition check finds a fault of its resolver (for example an ion short of H) is left out with an `IncompleteRealization` warning; when none remains the request is rejected.

1. Submit `POST /api/v2/operate/disorder-candidates` with a JSON object containing `scene_id`, `structure_id`, integer `expected_revision` and the generation parameters. The response is HTTP 202 with a `job_id`. Methods are `optimal`, `enumerate`, and `random`. Count is 1–64 and the expanded input limit is 2,000 sites. Optimal produces one candidate. When enumeration yields fewer alternatives, the result lists the actual outputs.
2. Poll `GET /api/v2/operate/disorder-candidates/<job_id>`. Status is `running`, `ready` (with `result`), `failed` (with `error` and `error_type`) or `cancelled`. Each viewer has one scientific worker and a bounded queue. HTTP 429 means the queue is full. A submitted job can be cancelled while MCK is running. Its eventual output is discarded.
3. Fetch `GET /api/v2/operate/candidates/<candidate_id>` for each selected preview. Pin both drawings to the same camera. A snapshot includes stable site IDs, site coordinates, retained endpoints and the MCK bond's integer `right_image_shift`.
4. Commit one selected handle through `POST /api/v2/operate/commit` with the original `scene_id`, `candidate_id`, `expected_revision` and a distinct `request_id` for retries. An intervening commit yields HTTP 409. `DELETE /api/v2/operate/disorder-candidates/<job_id>` releases uncommitted siblings. `POST /api/v2/operate/undo` restores the parent.
5. Fetch the committed revision through `GET /api/v2/export/revision?structure_id=...&revision=...&frame_ref=0` or `session.export_scientific_revision(ref)`. Save the `cif` string as UTF-8 and the `provenance` object as JSON. The sidecar records `cif_sha256`, `representation="p1"`, the committed fingerprint, the source and selection, MCK's disorder audit, export warnings and a scientific snapshot. A restored session can export the committed revision after closing its Scene.

To replay, load the source with the recorded byte digest, use the recorded MCK version and parameters, and match the chosen `realization_id` and `fingerprint`. A CIF alone omits stable session handles, candidate ancestry and the evidence for the occupancy choice. The sidecar retains those fields.

### Disorder resolution decision table

The loader (`load_crystal_disorder`, stored as `disorder_resolution` on the bundle, its scenes, and its metadata) and Resolve (`resolve_disorder`, stored as `analysis_disorder_resolution`) follow one table. Resolve never replaces the load-time record. `path` names the branch.

| Outcome | Status | Load `path` | Resolve `path` |
|---|---|---|---|
| No competing disorder: the detector, occupancy test, canonical classifier (`confirmed_disorder_sites`), or CIF scanner finds none | `no_disorder` | `detector` | `occupancy`, `exclusive`, `scanner` |
| A selection from the canonical input was applied | `candidates` | `mck`, `occupancy_major` | `primary`, `crystal_fallback` |
| The solver selected alternatives, but the selection could not be applied in full | `degraded` | `occupancy_override`, `mck_unmatched` | `optimal_reference`, `index_map` |
| The solver raised, returned no candidate, or returned an unusable one | `failure` | `mck_error`, `mck_empty`, `mck_malformed` | `crystal_fallback`, `empty_candidates` |
| MolCrysKit was refused by the version gate | `failure` | `mck_compat` | `mck_compat` |
| The source could not be read or inspected | `failure` | — | `load`, `inspect`, `missing_source` |

`crystal_fallback` reads the CIF through the same canonical in-memory reader as the loader, which accepts charge-typed symbols such as `Fe3+`. Its candidates are `candidates` and carry a `ResolverFallback` warning; when it fails too, the result is `failure`. A bundle without a CIF path is checked with the canonical classifier first: no competing sites is `no_disorder`, and confirmed disorder without a CIF is `failure` with `missing_source`. A row whose replica MolCrysKit reports as incomplete stays listed with an `incomplete` reason and an `IncompleteRealization` warning, and committing it is refused. `degraded` rows are listed, but their highlights or diff reference are incomplete. Diagnostics captured while the source is loaded and classified are added to `warnings`.
