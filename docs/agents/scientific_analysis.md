# Chemistry, validation, contacts and coordination networks

The scientific workbench runs each analysis on an explicit source revision.
The manifest records the source fingerprint, parameters and MolCrysKit
version. GUI, terminal, CLI and REST clients share the same capability names
and result schema. Discover the complete parameter and result schemas with
`mat-vis science list --json`. See the [job and export API](scientific_workbench.md).

| Capability | Parameters | Result in the artifact's `data` |
|---|---|---|
| `chemistry` | Optional `site_ids` list | Scientific sites and bonds, rings with `cycle_site_ids`, and the chemical identity, stereo, source and naming records used by the terminal inspector |
| `validate` | Optional MolCrysKit `profile`, `reference_formula` or clash and distance criteria | Individual checks, mapped site IDs, cell integrity and overall status |
| `validate_against` | Same parameters as `validate`, plus a target revision | Sanity checks on the target, target cell integrity against the source, and MolCrysKit topology preservation |
| `interactions` | Optional hydrogen-bond, halogen-bond and pi-stacking criteria, `molecule_site_ids` or a three-integer participant `image` | Source-wide score profile, individual contacts, resolved criteria, stable participants and overlay segments |
| `polyhedron_network` | Required `central` and `ligand` moieties, optional species IDs, source-site selectors, radial criteria and disorder policy | Per-realization shells, contacts, boundary differences, translation generators and rank |

## Inspect a selected site

Pass `{"site_ids":["atom~m0:a0"]}` with `chemistry` to inspect the selected atom,
its incident bonds, its ordered ring cycles and its chemical entity. Read
source site IDs from the current revision. The chemistry report preserves
MolCrysKit's unknown charges, ambiguous stereochemistry, line-notation
dialect and losslessness, and absolute-structure evidence wherever available.

Validation defaults to MolCrysKit's structure-scope profile. A complete crystal
receives all six sanity checks and cell integrity. Use `{"profile":"fragment"}`
for a deliberately partial fragment. Each check retains its original
`upstream_status`, message, details and source-site references. For example,
a formula comparison without a reference has `status: skipped`. An unparseable
reference yields `indeterminate`. Clash pairs retain both site IDs and the
reported distance. Their image is null when MolCrysKit supplies no translation.

## Inspect a contact

```bash
mat-vis science interactions tests/fixtures/scientific_contacts.cif -o contacts.zip
```

The fixture has a 1.84 Å hydrogen bond across image `[1,0,0]` and parallel
benzene rings 3.40 Å apart. Each contact carries an ID, role-named participants,
geometry, score and detector evidence. Each participant references the source
site or ring sites, molecule index and integer lattice image. A segment with
the same ID gives the endpoints in Cartesian Å. Its endpoints are H and
acceptor for hydrogen bonds, halogen and acceptor for halogen bonds, and
centroids for ring pairs. Geometry scores follow the reported MolCrysKit
criteria. Source-wide statistics remain in `source_profile` when a molecule
or image filters the visible records.

To change thresholds, pass parameters such as
`{"hydrogen_bond":{"min_dha_angle_deg":155},"pi_stacking":{"max_centroid_distance_A":4.2}}`.
Filter a retained result's contact IDs, family or pi subtype for display. Only
a new scientific parameter or revision requires a new analysis.

The artifact's `POST /bind` route accepts its source scene and revision plus
`contact_id`, `visible` and `kinds`. For example,
`"kinds": ["hydrogen_bond", "T_shape"]` shows hydrogen bonds and T-shaped
ring pairs. An empty list hides all families.

The workbench bounds contact and network searches to two million estimated
molecule-pair/image combinations. A request above this bound returns a
rejected artifact before the detectors allocate periodic-image tables.

## Inspect a periodic network

```bash
mat-vis science polyhedron_network tests/fixtures/scientific_polyhedron_network.cif \
  --params-json '{"central":"Na","ligand":"Cl","hard_cutoff":5.1}' -o network.zip
```

This fixture gives a three-dimensional corner-sharing network. Each contact
records two center identities, shared ligand images and the integer shift of
its right center. `source_molecule_sites` gives the source site IDs for each
parent molecule. `networks` retains MolCrysKit's shell criteria, species IDs,
rejection reasons, components, rank, and drop/add boundary perturbations.
`central_site_ids` and `ligand_site_ids` select molecules by source site.

For `disorder_policy: exclusive`, choose one `network_index` when drawing
segments. Each index describes a separate local condition. The reported
`configuration_status`, center and ligand disorder policies, contact
ambiguity and warnings qualify its interpretation. The network calculation
requires three periodic directions. A MolCrysKit refusal returns a rejected
artifact with its reason.

Supply `"network_index": 1` to bind the second local condition. Omitting
the index selects network 0, or the network named by an explicit contact ID.
A contact ID and network index must refer to the same output.
