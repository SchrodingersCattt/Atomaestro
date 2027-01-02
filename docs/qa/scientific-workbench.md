# Scientific workbench acceptance

This audit covers the [reference workflows](../architecture/scientific-workbench.md#reference-workflows)
in [#253](https://github.com/SchrodingersCattt/Atomaestro/issues/253).
It was first run on the application code at `7c5091a` with Python 3.12 and the
[CI dependency versions](../../requirements/ci-constraints.txt), including MolCrysKit 0.9.0.
The molecule-selection results below were updated for main at `3a715b4`,
which includes [#405](https://github.com/SchrodingersCattt/Atomaestro/pull/405)
and [#408](https://github.com/SchrodingersCattt/Atomaestro/pull/408).
Keep the issue open for the gaps below.

**DELIVERED** applies to the named workflow and fixtures. **PARTIAL** means a
supported path has gaps. **BLOCKED** identifies a step that cannot be
completed directly. **DEFER** identifies a separate verification task.

| Package and scope | Status | Verified behavior and limits | Implementation · tests · documentation |
|---|---|---|---|
| W0 · contracts and identity (S00–S02) | PARTIAL | Versioned schemas, typed refusals, sealed companions, legacy archives and site lineage survive reload. A viewport molecule or disorder PART selection gives the workbench every member site. A [browser case](../../tests/app/science_workbench_browser.js) (`molecule` mode) double-clicks a periodic water with hidden hydrogens and imports it; it counts as verified only once CI passes it. | [Registry](../../mat_viewer/workbench/registry.py), [artifacts](../../tests/contracts/test_scientific_artifacts.py), [lineage](../../tests/effects/test_site_lineage.py), [API](../agents/scientific_workbench.md) |
| W1 · chemistry and validation (S03, S15) | PARTIAL | Read-only site, bond, entity, ring and validation reports preserve unknown values and skipped checks. The browser exposes expandable records. Rings and findings can highlight their source sites without editing the report. The `highlight` browser mode exercises one ring and one failed check; it counts as verified only once CI passes it. | [Analysis](../../mat_viewer/workbench/analysis.py), [reports](../../tests/contracts/test_scientific_reports.py), [TUI](../../tests/tui/test_chemistry_inspector.py), [guide](../agents/scientific_analysis.md) |
| W2 · contacts and networks (S04–S05) | DELIVERED | Hydrogen, halogen and π contacts retain participants and signed images. Network reports retain rank, boundary evidence and separate disorder alternatives. Filtering a bound layer reuses the report. | [Interactions](../../mat_viewer/workbench/scientific_contacts.py), [networks](../../mat_viewer/workbench/scientific_network.py), [layers](../../tests/contracts/test_scientific_contact_layers.py), [guide](../agents/scientific_analysis.md) |
| W3 · disorder and construction (S06–S09) | DELIVERED | Replay a seeded ensemble, assign realizations by cell, carve whole molecules, compare terminations, stage one output, commit and undo. Coordinate edits and replacement carry source mappings. | [Assembly](../../mat_viewer/workbench/replica_assembly.py), [edits](../../mat_viewer/workbench/structural_edits.py), [construction](../../tests/contracts/test_scientific_construction.py), [replay](../../tests/operations/test_disorder_ensemble_replay.py), [guide](../agents/scientific_construction.md) |
| W4 · counterfactuals and comparison (S10–S11) | PARTIAL | Mapped CF0, packing transfer, clash refusals and two-input differences are covered. CF0 describes frozen geometry. Ambiguous mappings require an explicit map. Side-by-side CPU views share a camera. Interactive wipe and displacement overlays remain unverified. | [CF0](../../mat_viewer/workbench/counterfactual.py), [comparison](../../mat_viewer/workbench/comparison.py), [tests](../../tests/contracts/test_scientific_counterfactual.py), [guide](../agents/scientific_counterfactual.md) |
| W5 · geometric paths (S12) | DELIVERED | Fixed and variable cells, conformers, symmetry and reactive paths retain mapping, endpoint checks and frame diagnostics. Progress is λ. Generation accepts up to 256 frames and 100,000 site-images. GIF export accepts up to 128 frames. | [Paths](../../mat_viewer/workbench/paths.py), [projection](../../mat_viewer/workbench/artifact_projection.py), [tests](../../tests/contracts/test_scientific_paths.py), [guide](../agents/scientific_paths.md) |
| W6 · advanced construction (S13–S14) | PARTIAL | Ordered and statistical outputs have distinct identities. Selecting an ordered state requires explicit alternatives. Paired files preserve signed graph edges and winding. The [graph preview](../../mat_viewer/workbench/construction_preview.py) accepts up to 384 source sites and considers the first 256 edges. Large streamed views remain unverified. | [Forward](../../mat_viewer/workbench/forward_crystals.py), [bundles](../../mat_viewer/workbench/periodic_bundles.py), [forward tests](../../tests/contracts/test_scientific_forward.py), [graph tests](../../tests/contracts/test_scientific_bundles.py), [guide](../agents/scientific_construction_models.md) |
| W7 · jobs, export and QA (S16–S18) | PARTIAL | Staged cancellation, stale revisions, explicit Scene binding, native restoration and lossy projection refusals are covered. The browser checks below exercise selected exports. Cross-backend equivalence and large workloads are separate gates. | [Routes](../../mat_viewer/api/v2_science_views.py), [jobs](../../tests/contracts/test_scientific_job_routes.py), [I/O](../../tests/contracts/test_scientific_io.py), [fidelity guide](../agents/scientific_io.md) |

## Molecules and periodic images

- **DELIVERED** · Importing a double-clicked molecule. Selecting an atom gives
  its site, molecule index and image at `GET /api/v2/science/scenes/<scene_id>`.
  Selecting its [molecule parent](../../tests/selection/test_double_click_parent_selection.py)
  or a disorder PART lists every member atom of that displayed instance with
  its source `site_id`, `molecule_index`, periodic image and `parent_id`.
  Members hidden by the display options stay in the list, and a site selected
  both directly and through its parent appears once. The
  [Scene adapter](../../mat_viewer/app/science_views.py) takes membership from
  the same MolCrysKit assignment as the selection layer, and the
  [membership tests](../../tests/app/test_science_scene_molecule_selection.py)
  cover molecules, disorder PARTs and periodic copies. **Use selection** in the
  form imports this list. The `molecule` browser case covers a molecule parent and is pending CI.
  Server tests check that each listed image places its source site at a drawn
  atom. This found and fixed a lost translation in compact formula units
  (DAP-4), where the image omitted the whole-molecule shift.
  The [form](../../frontend/assets/science_forms.js) preserves images for
  `instances`. For `interactions`, supply `molecule_site_ids` and an explicit
  `image` to restrict a participant to one periodic copy.
- **DELIVERED** · Selecting H11 in the same fixture finds the whole water
  across the a face. The [center test](../../tests/contracts/test_scientific_reports.py)
  selects H₂O and N₂ by site and species. The unweighted centroid, mass-weighted
  center and heavy-atom centroid have x coordinates 11.8772, 11.6798 and
  11.6400 Å respectively. Each agrees with MolCrysKit and leaves the source
  fingerprint unchanged. [Display polyhedra](../agents/polyhedron_api.md)
  have separate center and ligand settings.
- **DELIVERED** · The same tests compare contacts and translation ranks 0–3
  with MolCrysKit, including a skew cell with a mixed image shift and
  distinct edge and verified face contacts. The network requires three
  periodic axes. Exclusive disorder describes local alternatives. Each
  displayed layer selects one network.

## Client and export checks

The [Python registry](../../mat_viewer/workbench/registry.py),
`mat-vis science list --json` and `GET /api/v2/science/capabilities`
returned the same descriptors. The [terminal](../../mat_viewer/tui/science_command.py)
listed the same 46 available tasks. For `scientific_contacts.cif`, all four
returned identical result data, kind, status and warnings for OW1 chemistry,
fragment validation and OW2 interactions at image `[1, 0, 0]`. Resolve the
labels OW1 and OW2 to source site IDs in the active revision before submission.

Reopening the same artifact directory in a fresh `EffectSession` reproduced
the CPU camera, render plan digest and PNG digest for a hydrogen bond, a π
stack and the three axial contacts in `scientific_polyhedron_network.cif`.
The five SVG downloads retained their manifests and matched the digests in
`view.json`. The [replay test](../../tests/contracts/test_scientific_reports.py)
checks the hydrogen bond, including the acceptor image, within one build.

The [browser cases](../../tests/app/test_science_workbench_browser.py) sample
the seven reference workflows in order with `contacts`, `network`, `replicas`,
`surface`, `cf0`, `path` and `core`. The last case binds a supercell result
to a background Scene, checks the active tab and report, then explicitly
binds it to the active Scene. The page shows both panels before commit.
The browser filters corner contacts. Python checks edges and verified faces.
The `bundle`, `statistical` and `io` cases exercise companion files, ordered
state selection and native restoration. The [browser guide](../agents/scientific_workbench_gui.md)
lists the contents of each download.

## Reproduce the checks

Use the repository root and the [CI browser setup](../../.github/workflows/ci.yml).
The [browser driver](../../tests/app/science_workbench_browser.js) uses Dash
and an independent REST client.

```sh
python -m pytest -q tests/contracts/test_scientific_*.py tests/effects/test_site_lineage.py \
  tests/operations/test_scientific_*.py tests/operations/test_disorder_ensemble_replay.py \
  tests/selection/test_double_click_parent_selection.py tests/tui/test_chemistry_inspector.py \
  tests/topology/test_polyhedron_specs_mck04.py tests/app/test_science_scene_molecule_selection.py
MATTERVIS_REQUIRE_BROWSER=1 python -m pytest -q tests/app/test_science_workbench_browser.py \
  tests/app/test_scientific_construction_browser.py
```

**DEFER** · The [recorded timings](../architecture/scientific-workbench.md#reproduce-the-performance-measurements)
cover specific fixtures and one host. The broader [performance matrix](https://github.com/SchrodingersCattt/Atomaestro/issues/129)
and [physical GPU checks](https://github.com/SchrodingersCattt/Atomaestro/issues/321)
require their own evidence.
