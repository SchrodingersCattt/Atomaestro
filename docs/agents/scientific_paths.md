# Geometric paths between structures

The scientific workbench runs MolCrysKit paths on immutable endpoint
revisions. It retains the atom correspondence, each frame's physical cell,
endpoint residuals and a dimensionless progress coordinate, λ. The result
contains geometry for inspection or as an initial path for a later
calculation. Each frame carries its order and λ. Energies and elapsed
simulation times require a separate calculation or measurement.

Each frame's `native_member` holds its exact ExtXYZ slice, including
unwrapped positions and site identity columns. A viewer can fetch one
selected image without reading or parsing the complete trajectory.
The per-frame `bounds_A` values are Cartesian minima and maxima of the
unwrapped atom centers. They support a single camera fit across the path.

| Capability | Inputs | Model |
| --- | --- | --- |
| `interpolate_crystal` | Two ordered, fixed-cell crystals | Proper rigid molecular motion using `se3_screw`, `com_so3` or `slerp` |
| `interpolate_crystal_vc` | Two three-dimensionally periodic crystals | Variable-cell lattice geodesic with fractional COM interpolation and quaternion rotations |
| `interpolate_conformer` | Two ordered conformers in the same cell | Molecular rigid motion and internal coordinates, with optional ordered `ring_sites` and acyclic `torsion_bonds` |
| `symmetry_path` | Two crystals plus a fractional `rotation` and `translation` | MolCrysKit checks that the given operation generates the target and admits a proper rigid molecular path |
| `generate_symmetry_path` | One crystal plus the fractional operation | MolCrysKit generates the second endpoint and checks its correspondence |
| `reactive_path` | Two fixed-cell crystals, a complete `site_map`, and `rigid_groups` | Mapped geometric interpolation with explicit endpoint bond changes, optional free-atom arcs and per-group product images |

## Generate and inspect the reference trajectory

```bash
mat-vis science interpolate_crystal tests/fixtures/scientific_path_start.cif \
  --target tests/fixtures/scientific_path_end.cif \
  --params-json '{"n_images":5,"method":"se3_screw"}' -o path.zip --json
```

The fixture contains one bent H–O–Cl unit. Its target changes the CIF
row order and straddles the a face. The unique element-labelled molecular
graph maps the source indices 0, 1, 2 to target indices 1, 2, 0.
The common mapping policy in the [comparison API](scientific_counterfactual.md)
uses recorded lineage when available. Multiple equivalent atom or molecule
assignments require an explicit `site_map`. The mapping names stable source
and target IDs and must be complete, bijective and element/isotope preserving.
Rigid and conformational methods also check molecular partitions and MCK bond
roles. A rigid fit exceeding `endpoint_tolerance_A` produces a rejected
artifact with a reason and zero frames.

Submit the same public capability name and parameters to `POST /api/v2/science/jobs`.
Provide the source and target Scene IDs, structure IDs and revisions as
documented in the [scientific workbench API](scientific_workbench.md).
The Dash results drawer accepts either endpoint selection and loads the
selected image on demand. The CLI and TUI use the same adapters. Paths retain
the current revision of both inputs.

## Read the archive

| Member | Contents |
| --- | --- |
| `manifest.json` | Input revisions and fingerprints, parameters, MCK version and SHA-256 of each companion |
| `path.extxyz` | All Cartesian coordinates in Å, original cell basis, PBC flags, atom identities, frame number and λ |
| `frames/0000.cif` and subsequent members | Per-frame P1 geometry for crystallographic viewers; the CIF atom-site loop includes its zero-based source index |
| `path.json` | Indexed frame table, correspondence and integer image shifts, source/target fingerprints, parameters, MCK version and diagnostics |
| `reactive.json` | MCK's reactive path record for a `reactive_path` result |

Read a molecular trajectory with `molcrys_kit.io.read_extxyz("path.extxyz", index=":")`.
Use `ase.io.read("path.extxyz", index=":")` to preserve flat reactive images.
Their `reactant_molecule_index` is source provenance. Molecular membership may
change along a reactive path. Cartesian feature comparisons across frames
should use the ExtXYZ cell or the original row vectors in `frames[].cell_A`.
CIF preserves the cell metric and may be opened in the reader's conventional
Cartesian orientation.

Every correspondence row records the source and target site IDs, their
original labels, global indices, refined image shifts, and the extra target lattice
image selected by the path. The adapter measures the maximum atom deviation
from each mapped endpoint using the cell's minimum image convention.
The default endpoint tolerance is 10⁻⁵ Å. MCK checks for hard clashes in
each sample. The manifest gives the total and up to 32 source-linked pairs
per affected frame plus the thresholds used. Geometric path artifacts carry
coordinates and identity. Refined displacement parameters, forces and
electronic-structure results belong to their input revision.
The ExtXYZ text columns percent-encode site IDs containing spaces, quotes or
other reserved characters. The literal IDs appear in `path.json`.

## Select internal coordinates and reaction groups

`ring_sites` takes consecutive source IDs from one MCK-classified simple
cycle. `torsion_bonds` takes pairs of source IDs; each bridge needs neighbors
on both ends. The adapter checks ring-edge deviations at every generated
sample against `ring_bond_tolerance_A` (default 0.10 Å). It checks the signed
geometry of mapped tetrahedral covalent neighborhoods on nonreactive paths.
Invalid ring order, an unreachable proper rotation and changes in this
handedness check return a qualified refusal. The result records the ring
and the maximum measured closure deviation in Å.

For a reactive path, declare `site_map` even for endpoints with the same
CIF site order. Each `rigid_groups` entry takes `sites`, optional `name`,
`unwrap_mode` and integer `product_image`. Atom pairs in `bond_changes`
name stable reactant IDs and specify `reactant_bonded` and `product_bonded`.
They must cover the MCK endpoint bond changes. `free_atom_arcs` associates a
moving `site` with its `pivot`. The MCK diagnostics include per-image
scheduled angles, closest nonbonded approaches and any new geometric contacts.

The service accepts 2–256 frames and up to 100,000 site-images. Automatic
unique-graph matching and pairwise reactive/symmetry operations have
additional bounds available through their typed refusal responses.
Workers check cancellation between molecular fits and frame exports, and
again before publishing the atomic archive. A single upstream solver call
already in progress returns at its own boundary.
