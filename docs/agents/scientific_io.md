# Scientific file import and export

`scientific_io` audits one immutable revision or retained candidate. Its default
`preflight` mode runs the selected writer and reader and returns a field-by-field
report. The source summary includes the import format, frame, number of sites and
molecules, periodic axes, occupancy, isotope, explicit formal charge, ADP and
symmetry evidence. Use the parameter form in the scientific workbench or run
the same request with `mat-vis science`.

```sh
mat-vis science scientific_io input.cif --params-json '{"format":"poscar"}' --json
mat-vis science scientific_io input.cif --params-json '{"format":"poscar","mode":"export"}' -o model.zip
mat-vis science scientific_io input.cif --params-json '{"format":"cif","representation":"asu","strict":true}' --json
```

In `export` mode, `data.projection_member` identifies the requested file in
the ZIP and `data.native_member` identifies the authoritative source. Inspect
`data.fields` for the actual readback. A row can be preserved, absent in the
source, changed, lost, or unverified when the writer does not give a unique
site correspondence. With `strict: true`, a change, loss or unverified field
returns a rejected result with a reason and no files. Exporting leaves the
scientific revision and the Scene unchanged.

## Format matrix

| Format | What the workbench checks | Scientific interpretation |
|---|---|---|
| Native JSON | The sealed scientific fingerprint, site arrays, chemistry, symmetry, periodic bond records, revision properties and companion SHA-256 | The native operand can be imported into another scientific session. It preserves explicit neutral charge and distinguishes it from an unknown charge. |
| CIF, P1 | MCK writes the expanded cell, then reads it to compare sites, positions, occupancies, isotopes, charges, ADPs, labels and signed image bonds | A P1 declaration describes the exported geometry. The source operation set and its evidence remain in the native companion. Labels can change where symmetry-related sites shared one source label. |
| CIF, true ASU | An explicit validated non-P1 operation set, the declared operations on readback, and expansion to the source species, positions and occupancies | Missing non-P1 evidence or an expansion mismatch produces a refusal. Use the reported ADP and identity rows to judge the current MCK writer. |
| ExtXYZ | The selected MCK frame, molecular partitions, per-site columns, periodic axes, lattice and edge records | MCK restores explicit bond/role records from its own ExtXYZ headers. Simpler files carry less chemical or symmetry evidence. |
| POSCAR | Lattice metric, species and positions from the MCK VASP writer and reader | Source site IDs, labels, refined occupancy, isotopes, formal charge masks, ADPs and bond evidence require the native companion. A missing full-rank source cell produces a refusal. |
| Plain XYZ | Species and Cartesian coordinates via ASE | The format has no periodic cell or signed bond images. A finite original frame retains its Cartesian origin and PBC in the science model. Dash can assign a cell solely to draw it. |

The synthetic P−1 fixture `tests/fixtures/scientific_io.cif` has eight
expanded sites. It contains two carbon-13 sites with explicit charge zero,
oxygen sites with unspecified charge, two refined fluoride alternatives,
anisotropic carbon ADPs, and paired C–O bonds crossing the a boundary.
On MolCrysKit 0.9.0 the P1 projection reads back its isotope, occupancy,
charge masks, tensors and signed bond images. Its true-ASU projection
recovers the eight sites and both operations and reports changed ADPs.
The values and checks for each submitted file take precedence over this
fixture's matrix.

## Restore the original scientific input

Successful scientific archives include `inputs/0.json` and, for a two-input
calculation, `inputs/1.json`. The manifest names each member and records the
local revision, source bytes checksum and scientific fingerprint. The native
file stores the scientific contents independently of a filesystem path or
Scene name. Read it even after the original GUI session closes.

```python
from zipfile import ZipFile
import json
from mat_viewer.effects.native_io import read_native

with ZipFile("model.zip") as archive:
    manifest = json.loads(archive.read("manifest.json"))
    source = manifest["inputs"][0]
    crystal, properties, evidence = read_native(
        archive.read(source["member"]), expected_fingerprint=source["fingerprint"]
    )
```

The native member and every artifact structure record store the crystal with
`CrystalCodec` (`atomaestro.crystal/v1`). A bare crystal body from an older
file still loads. Session files use the same codec. The CLI, terminal and
Dash accept an extracted `.native.json` file.
To run an analysis in a fresh session use
`mat-vis science composition original.native.json --json`. To inspect it
visually, use `mat-vis serve --input original.native.json` or the Dash upload
control. Older v1
archives can lack a revision operand. They can use the matching live
revision and stored fingerprint. A missing original and a differing
fingerprint cannot be substituted by a displayed structure. Native
graph/structure bundles use their separate MCK graph and sidecar contracts.

Python callers working in pymatgen can register
`MolecularCrystal.from_pymatgen(structure)` directly in an `EffectSession`;
`scientific_io` audits the resulting MCK scientific records. For input from
ASE, the scientific loader carries named arrays, explicit molecular
partitions and periodic flags into MCK. Rich ExtXYZ and file-only XYZ remain
distinct. The archive limit is 64 MiB. Interactive file preflight accepts
up to 10,000 source sites.
