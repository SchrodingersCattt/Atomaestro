# Install, dependencies, and the packaged example

Install from a built wheel. The tested combination is exact: the merge
gate only exercised one set, and a wider range is unsupported until a
tested range replaces it.

| Distribution | Requirement | Extra |
|---|---|---|
| numpy | `==2.2.6` | runtime |
| ase | `==3.29.0` | runtime |
| molcrys-kit | `[desktop]==0.9.0` | runtime |
| networkx | `==3.4.2` | runtime |
| pymatgen | `==2025.10.7` | runtime |
| platformdirs | `>=4.2,<5` | runtime |
| plotly | `==7.1.0` | runtime, and `plotly`, `web`, `all` |
| dash | `==4.5.0` | `web`, `all` |

`matplotlib` and `pillow` stay unbounded. `kaleido`, `textual`,
`scikit-image`, `pyvista`, and `wgpu` stay on the ranges already
published for those extras. `platformdirs` 4.12.4 is the lock-file
resolution and satisfies `>=4.2,<5`.

`networkx` and `pymatgen` are imported by this package. Declaring them
keeps an environment from resolving a different version than the one
next to MolCrysKit 0.9.0. `pymatgen` also requires `plotly>=5`. The
base install pins `plotly==7.1.0` so that requirement cannot select a
newer Plotly. The `plotly`, `web`, and `all` extras repeat the same pin.

## Unsupported combinations

`mat_viewer.distribution.UNSUPPORTED_COMBINATIONS` is the list. The
ones that change an install decision:

- NumPy other than 2.2.6, including NumPy 2.5. Its `ndarray.shape`
  deprecation inside ASE fails a suite that treats warnings as errors.
- ASE other than 3.29.0, including 3.29.0 paired with a different NumPy.
- MolCrysKit other than 0.9.0. `mck_compat.registry.PIN` is `0.9.0`.
  A wider runtime gate has not landed.
- Dash other than 4.5.0. The old floor `dash>=2.18.2` is unsupported.
- Plotly other than 7.1.0, including Dash 4.5.0 with a different Plotly.
- Plotly.js other than 4.1.1 for the private gl3d fields in
  `frontend/assets/mattervis.js`. A different published
  `Plotly.version` skips those fields. The JavaScript gate is owned by
  the viewer assets; this pin does not rewrite it.
- networkx other than 3.4.2, and pymatgen other than 2025.10.7.

The strings are also `requirement(name)` in
`mat_viewer.distribution.dependencies`.

## Start from any directory

The wheel does not need the repository as the working directory. The
packaged structure is synthetic NaCl:

```python
from mat_viewer.distribution import bundled_example_path
from mat_viewer.loader import build_loaded_crystal

loaded = build_loaded_crystal(
    name="synthetic-nacl",
    cif_path=bundled_example_path(),
)
```

`mat-vis render` accepts that CIF path and a CPU backend. Presets,
scene files, and config are written under the platform user directories
described in [`../architecture/user-state.md`](../architecture/user-state.md).
They are not written under `site-packages`.

Two operating-system users get two data directories. A preset saved by
one user is not visible to the other.

`scripts/data/DAP-4.cif` remains a checkout catalog entry. It is not
shipped in the wheel. The packaged example is the synthetic cell under
`mat_viewer/distribution/data/`.
