# Frozen geometry edits, packing transfer and comparison

Use `structure_inventory` to read the molecules, formulas, stable site IDs and
known molecular charges of each input. In a request, one site ID identifies
its entire molecule. Assign a role and an integral charge to every molecule,
including spectators. Supply orbit IDs for the complete inventory when
selecting crystallographic orbits by those IDs.

| Capability | Source | Target | Scientific result |
| --- | --- | --- | --- |
| `structure_inventory` | Crystal | — | Molecules with site IDs, labels and known charges |
| `apply_chemical_edit` | Parent crystal | Crystal containing a complete replacement molecule | One selectable CF0 or a qualified refusal |
| `transfer_packing` | Packing template | Crystal providing the composition | One selectable CF0 in the template cell or a qualified refusal |
| `compare_structures` | Reference | Target | Site, cell, composition, bond and intermolecular-contact differences |

## Replace a molecule and inspect the result

The synthetic CIF pair shipped under `tests/fixtures/` has two water molecules
and an independent ammonia template. This example constructs one neutral
ammonia in the first water's site, explicitly retains the two original hydrogen
identities, and compares the frozen geometry with the original cell. Resolve
the labels on each input first. Labels here are unique in these P1 fixtures.

```python
from pathlib import Path

from mat_viewer.effects import EffectSession
from mat_viewer.workbench.service import ScientificWorkbench, import_file

fixtures = Path("tests/fixtures")
session = EffectSession()
parent = import_file(session, fixtures / "scientific_cf0_parent.cif")
replacement = import_file(session, fixtures / "scientific_cf0_replacement.cif")
board = ScientificWorkbench(session, "scientific-results")
p = {s.label: s.site_id for s in session.snapshot(parent).sites}
t = {s.label: s.site_id for s in session.snapshot(replacement).sites}
request = {
    "inventory": [
        {"site": p["OW1"], "role": "donor", "charge": 0},
        {"site": p["OW2"], "role": "spectator", "charge": 0},
    ],
    "role": "donor", "scope": "role",
    "source_site": p["OW1"], "replacement_site": t["N1"],
    "source_formula": "H2O", "source_charge": 0, "target_charge": 0,
    "placement": {"source_anchor": p["OW1"], "target_anchor": t["N1"], "samples": 4},
    "mapping": {p["HW1"]: t["H1"], p["HW2"]: t["H2"]},
    "seed": 7,
}
artifact = board.run("apply_chemical_edit", parent, request, target_ref=replacement)
assert artifact["data"]["outcome"] == "CONSTRUCTED"
archive = board.artifacts.path(artifact["artifact_id"])
preview = board.preview(artifact["artifact_id"], 0)
assert session.current_ref(parent.id) == parent
preview_report = board.run("compare_structures", parent, target_ref=parent,
                           target_candidate_id=preview.candidate_id)
committed = session.commit_candidate(preview.candidate_id, expected_revision=parent.revision)
diff = board.run("compare_structures", parent, {}, target_ref=committed.output_ref)
assert diff["data"] == preview_report["data"]
assert diff["data"]["composition_delta"] == {"H": 1, "N": 1, "O": -1}
assert len(diff["data"]["contacts"]["removed"]) == 1
```

For site-local edits choose `scope="sites"` and supply representative `sites`.
For orbit-complete selection use `scope="orbit"` and a representative from
each orbit. A role edit applies the exemplar's local correspondence to every
selected molecule. Choose individual sites when the role has different local
orders. `source_anchor` and `target_anchor` take stable site IDs or the explicit
value `com`. MolCrysKit checks retained atom identities and the caller's charge
and formula guards. A `mapped` orientation uses at least three noncollinear
retained pairs. A `sample` orientation uses the recorded seed and sampling
budget. Interactive requests allow up to 256 orientations and two million
site-trials or site-images.

Open `cf0/provenance.json` in the ZIP to read MolCrysKit's parent and result
hashes, attempted placements, retained/deleted/created atom IDs, per-site
rotations and composition accounting. Successful archives also contain
`cf0/cf0.cif` (P1) and `cf0/cf0.extxyz`. A CF0 geometry is frozen.
Energetics and relaxation require an external calculation. Incompatible
chemistry or exhausted placement samples return `INCOMPATIBLE` or `CLASH`
with evidence and zero structure members. An invalid source selector carries
request-level evidence in `cf0/request-refusal.json`.

## Transfer a composition to template packing

Describe both complete inventories and one placement per assigned role.
Each `site_mapping` entry maps a composition molecule to its template
site using one stable atom ID per molecule. Each role's retained atom
`mapping` runs from the template exemplar to the composition exemplar.
A changed reduced role ratio requires `stoichiometry` naming the vacant
template sites and inserted composition molecules. Insertions use an explicit
fractional anchor in the template cell. Anchors outside the unit interval
retain the requested lattice image.

For the example above, keep the donor site and declare the spectator vacant.

```python
transfer = {
    "template_inventory": request["inventory"],
    "composition_inventory": [{"site": t["N1"], "role": "donor", "charge": 0}],
    "role_placements": {"donor": {
        "template_site": p["OW1"], "composition_site": t["N1"],
        "placement": request["placement"], "mapping": request["mapping"],
    }},
    "site_mapping": {t["N1"]: p["OW1"]},
    "stoichiometry": {"vacant_template_sites": [p["OW2"]]},
    "seed": 7,
}
packed = board.run("transfer_packing", parent, transfer, target_ref=replacement)
assert packed["data"]["provenance"]["formula"] == {"H": 3, "N": 1}
```

## Interpret a comparison

For independent structures submit an injective `site_map` from source site
IDs to target site IDs. It may cover a subset. The report returns unmatched
sites on both sides and explicitly records any declared change of element.
Matching fingerprints or CF0 ancestry with a verified parent fingerprint
provide correspondence automatically. For small ordered cells,
`match="unique_graph"` verifies MolCrysKit's atom assignment against a unique
element-labelled molecular graph isomorphism. Equivalent atom choices and
repeated molecular formulas require an explicit map.

In a common lattice, displacements use MolCrysKit's shortest Cartesian
periodic image. The report records the displacement vector in Å and the signed
target image for every matched site. For different bases the default gives
separate cells, volumes, atom counts and correspondences. Choose
`cell_policy="fractional_source_basis"` only when the fractional axes
correspond. This expresses displacements in the source cell and removes the
homogeneous deformation. Different PBC masks require a separate cell mapping.

Bond comparisons keep roles and signed image shifts. Contact comparisons use
the same MolCrysKit interaction criteria on both inputs and retain participant
IDs, geometry, scores and source evidence. `removed` and `added` mean that an
edge has no counterpart under the declared map. With a partial map these
lists also include edges touching unmatched sites. Set `include_interactions`
to `false` for a coordinate and covalent/coordination bond comparison only.
