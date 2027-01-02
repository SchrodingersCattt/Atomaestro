# External validation records

Keep the inputs, paths, diagnostics, receipts,
screenshots and machine details local. Use a clean directory outside the
checkout and any synced storage.

## Mercury stored sites (#322)

Use an authorized real Mercury export on its owner's computer. Never upload
it. Install the current checkout locally with its constrained dependencies.
Set FILE to its local absolute path. For each zero-based index N run

```bash
mat-vis render "$FILE" --frame "$N" -o "stored-$N.png" --backend cpu --json > "stored-$N.json"
```

Check the receipt's source.frame and source.selected_frames. To inspect the
handoff locally, run the following with the same interpreter. It checks each
frame against the upstream parser. A pass only indicates agreement between
two paths sharing a reader. Do the independent comparison below as well.

```bash
python - "$FILE" <<'PY'
import sys
import numpy as np
from molcrys_kit.io import read_mryx_atoms
from mat_viewer.loader import load_structure_input

frames = read_mryx_atoms(sys.argv[1], index=":")
loaded = load_structure_input(sys.argv[1], frame_indices=list(range(len(frames))))
if not frames or loaded.total_frames != len(frames):
    raise ValueError("frame count mismatch")
for n, (atoms, frame) in enumerate(zip(frames, loaded.frames, strict=True)):
    b = frame.bundle
    if frame.index != n or b.frame_info["mryx"]["structure_index"] != n:
        raise ValueError("frame order mismatch")
    np.testing.assert_allclose(b.M, atoms.cell.array, atol=1e-8, rtol=0)
    np.testing.assert_allclose([a["cart"] for a in b.raw_atoms], atoms.positions,
                               atol=1e-8, rtol=0)
    np.testing.assert_array_equal([a["label"] for a in b.raw_atoms], atoms.arrays["label"])
print("Parser-to-viewer checks passed. Mercury comparison still required.")
PY
```

In Mercury independently check document order and frame count, cell lengths
and angles, site counts, labels, elements and fractional coordinates in the
same basis. Verify Cartesian positions in Å after basis conversion. Record
the export precision and agreed tolerance, any wrapping offsets and every
mismatch privately. Check first-frame loading and the Dash stored structure
selector on a **local** server. Confirm warnings and provenance for unsupported
bond types, disorder and ADPs. Unit occupancies are placeholders. Stored
sites may be asymmetric. Session restoration, symmetry expansion and
round-tripping are outside [the import contract](../mryx.md).

Private record fields: date, Mercury version, Atomaestro SHA, MolCrysKit
version, per-check pass/fail, discrepancies, resolution and reviewer.
Public summaries must omit structures, counts, labels, compositions,
coordinates, raw diagnostics, identifiers and filenames.

## Second physical GPU (#321)

[Physical Intel Iris Xe evidence for the 0.0.8 release and the issue pin](https://github.com/SchrodingersCattt/Atomaestro/issues/321#issuecomment-7830378709)
and
[Apple M5 (Metal) receipts for the issue pin and main](gpu-321-apple-m5/README.md)
are recorded separately.
The following is a blank reproduction template.

Run on a verified physical GPU other than NVIDIA A800-SXM4-80GB. Make
separate clean worktrees and Python environments for the issue pin
`5a9af705ae53afe10b644ad393b08c7a13bc9b0e` and current origin/main
(command review baseline `6aec961045efff716dce5007e53123cc400b1ec7`).
Record the resolved SHA for each. The historical build pins MolCrysKit via
Git. Run from each worktree with a fresh absolute receipt directory OUT.

```bash
git rev-parse HEAD > "$OUT/sha.txt"
python -m pip install -c requirements/ci-constraints.txt -e ".[gpu]"
python -c 'import importlib.metadata as m; print(m.version("wgpu"))' > "$OUT/wgpu.txt"
mat-vis capabilities --require gpu --json > "$OUT/capabilities.json"
echo $? > "$OUT/capabilities.exit"
mat-vis render benchmarks/structures/ionic_nacl.cif -o "$OUT/nacl-gpu.png" --backend gpu --json > "$OUT/render.json"
echo $? > "$OUT/render.exit"
```

Keep both JSON files per revision. Require both exits zero. Locate the
`gpu` entry in `capability_details` and inspect its `probe`, then inspect
`result.metadata.gpu` on the render receipt. Both must have boolean
`available` and `hardware_accelerated` true and the same identified
hardware adapter. Reject missing, CPU, software, unknown, VM-only and A800
evidence. Require `result.metadata.actual_backend` equal to `gpu` and
`result.metadata.fallback` present and JSON null. Verify the PNG hash.
The main run supplements the pinned check.

| SHA | Date / OS | Physical device and verification | Vulkan / Metal / D3D12 | Driver / wgpu | Both exits | Probe / render checks | PNG SHA256 | Private receipts | Reviewer |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Issue pin | | | | | | | | | |
| Current main | | | | | | | | | |
