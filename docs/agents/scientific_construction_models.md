# Symmetry construction and periodic bundles

These capabilities use the scientific jobs, archive and preview APIs. Run
`mat-vis science list --json` for each input schema, result schema and required
MolCrysKit symbols.

| Capability | Inputs | Artifact |
|---|---|---|
| `construct_molecular_crystal` | Cell, symmetry, rigid templates and fractional poses, with an optional source revision | Ordered structure, expanded P1 and true-ASU CIFs, mapped sites and site-symmetry diagnostics |
| `construct_statistical_disorder` | Same inputs, occupation and optional joint constraints | `StatisticalDisorderModel` with two marginal CIF projections and a matched companion for each |
| `select_ordered_realization` | Statistical artifact ID or paired average CIF and companion JSON, plus one alternative ID per orbit | Explicit ordered realization, P1 geometry and realized symmetry |
| `build_periodic_chains` | Fragment templates, ports, rules, cell/PBC, translation or screw closure | `PeriodicBundle` with signed graph, winding, validation and projection |
| `inspect_periodic_bundle` | Native structure file and matching JSON | Validated structure/graph pair with signed edges and fragment instances |

## Place symmetry-related molecules

```sh
mat-vis science construct_molecular_crystal \
  --params-file tests/fixtures/scientific_forward_poses.json -o ordered.zip
```

The example supplies a 12 Å cubic cell and an explicit P−1 group. Its
two-atom template at fractional position `[0.14, 0.2, 0.3]` produces two
molecules. `ordered/asu.cif` has two atom rows and both symmetry operations.
`ordered/p1.cif` contains four expanded rows. Reopening either file gives the
same four sites. The manifest identifies each molecule's generating operation
and pose. The display job assigns colors from those archived operation
indices. To obtain a native construction image, post
`{"view_mode":"native"}` to `/api/v2/science/artifacts/<id>/views` and
poll the returned job. Its export includes a separate `view.json` with the
scientific artifact ID, visualization ID, renderer build, camera, options
and image digest. Scientific ZIPs from capability version 2 contain the
native scientific companions. Version 1 ZIPs retain their original image
members.

Use a source molecule by passing `{"identifier":"guest","source_site_id":"ID"}`
as a template. The ID must name a site in an ordered finite molecule.
Prescribed templates can carry explicit isotope, known or unknown formal
charge, stereochemistry, and typed bonds with lattice images. A source
molecule's original indices and coordinate caches stay with the input.
Measured Cartesian tensors and vectors rotate with each generated pose.
Each generated site keeps its own lineage edge, so one template site can
carry a different Cartesian transform on each symmetry mate.

Omit `cell` to use the source lattice. Supply fractional operation strings,
a space-group number/symbol, or use the explicit symmetry from the loaded
crystal. Hall setting, origin choice, basis and tolerances are passed to
MolCrysKit. The adapter reports the site stabilizer, orbit, orientation
multiplicity and incompatibility diagnostics. The input and optional expected
composition/charge remain attached to the result.

## Choose a realization of a statistical model

Put the same example's anchor at `[0,0,0]`. Inversion leaves the anchor
fixed, while the two distinguishable template atoms make the ordered pose
incompatible. `construct_statistical_disorder` produces an average with
occupancies 1 for C and 0.5 for each of the two O positions. The report lists
every orbit's alternative IDs, probabilities and vacancies, with MolCrysKit's
assessment of any supplied joint constraints. Marginal occupancies alone leave
the joint distribution unknown.
The occupancy preview uses each site's nearest periodic image around its
orbit center and fits the camera to these sites. The CIFs retain both
crystallographic representations.

`average/p1.cif` is paired with `average/disorder.json`; `average/asu.cif`
is paired with `average/asu.disorder.json`. Each companion records a digest
of its own CIF. The workbench keeps full molecular states, site identities,
tensors, occupancies and joint constraints in the companion. A companion that
MolCrysKit cannot serialize losslessly yields a typed refusal.

To select an archived model, use its `artifact_id`. For an external model, pass
the exact UTF-8 CIF in `average_cif`, its matching JSON in
`companion_text`, and an explicit `selections` object mapping every orbit to a
positive-weight alternative ID. The Dash result offers the same choices.
Selection runs without a launch revision. To stage the resulting ordered
structure, choose the destination revision at preview time. The output
records the realized operation count separately from the average source group.

## Build and inspect a periodic graph

```sh
mat-vis science build_periodic_chains --params-file tests/fixtures/scientific_chain_winding.json -o chain.zip
# Unpack the archive, retaining both files in bundle/.
mat-vis science inspect_periodic_bundle bundle/structure.cif --sidecar bundle/structure.json -o checked.zip
```

The example builds two periodic cycles in a skew cell. Each cycle winds once
along +a. The default CIF is a geometry projection. The paired JSON preserves
the atom, chain, fragment and repeat IDs, node transforms, port/rule IDs,
signed integer edge images and closure metadata. The paired-file contract
also supports ExtXYZ, XYZ and POSCAR. Choose `format` on construction.

The graph projection links fragment centroids at the stored endpoint lattice
images. The signed edges describe fragment connections. Atom-level valence
and bond orders are outside this geometry model. The analyzer verifies the
MolCrysKit digest, atom identity arrays, node/instance correspondence and
calculated cycle rank/winding. Native graph results have their own coordinate
system and cannot be committed as an inferred molecular bond graph.

Both periodic capabilities accept standalone requests. POST
`{"capability":"build_periodic_chains","parameters":{...}}` to
`/api/v2/science/jobs` without a Scene for a fully explicit construction.
For `inspect_periodic_bundle`, pass the exact structure bytes as
`structure_base64` and the matching JSON bytes as `sidecar_base64`, or
pass its exact UTF-8 text in `sidecar_text`. File choosers keep original line
endings through base64 transport. Uploading file
contents works across machines. The server chooses its own temporary paths.
When building with a bound source, omitted `cell` and `pbc` use that
revision's cell and periodicity.

Interactive requests admit up to 4,096 periodic atoms and 2,048 fragment
instances, with a separate budget for the cell and collision search radius.
The version 2 report lists the graph edges and fragment instances. The
inline raster includes up to 384 atoms and draws the first 256 graph edges.
The native files and validation report retain the complete graph. Forward jobs admit up to 2,048 symmetry-expanded
template sites. These are workbench allocation bounds.
