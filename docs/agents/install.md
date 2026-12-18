# Install, dependencies, and the packaged example

Install from a built wheel. Ranges with upper bounds live in
`pyproject.toml`. Exact versions live only in
`requirements/ci-constraints.txt`. That file is the CI lock. It is what
the merge gate installs. It is not the library install metadata.

| Distribution | pyproject range | Where |
|---|---|---|
| numpy | `>=2.2,<2.6` | runtime |
| matplotlib | unbounded | runtime |
| pillow | unbounded | runtime |
| ase | `>=3.29,<3.30` | runtime |
| pydantic | `>=2,<3` | runtime |
| platformdirs | `>=4.2,<5` | runtime |
| molcrys-kit | `[desktop]>=0.9.0,<0.11.0` | runtime |
| plotly | `>=5,<8` | `plotly`, `plotly-export`, `web`, `all` |
| dash | `>=2.18.2,<4.6` | `web`, `all` |

`networkx` and `pymatgen` are not base dependencies. They stay
transitive through molcrys-kit and are exact-pinned only in the CI
lock. Plotly is optional. The lock records numpy 2.2.6, ase 3.29.0,
molcrys-kit 0.10.0, networkx 3.4.2, pymatgen 2025.10.7, dash 4.5.0,
plotly 7.1.0, and platformdirs 4.12.4. NumPy 2.3, 2.4, and 2.5 remain
installable. `pytest.ini` already ignores the `ndarray.shape`
deprecation that ASE 3.29 and scikit-image raise under NumPy 2.5.

molcrys-kit stays `>=0.9.0,<0.11.0` because the runtime gate accepts
that range, including verified 0.9.1 and 0.10.0. Do not narrow it to `==0.9.0`.

`kaleido`, `textual`, `scikit-image`, `pyvista`, and `wgpu` stay on the
ranges already published for those extras. `platformdirs` 4.12.4 is the
lock-file resolution and satisfies `>=4.2,<5`.

## Unsupported combinations

`mat_viewer.distribution.UNSUPPORTED_COMBINATIONS` is the list. The
ones that change an install decision:

- NumPy outside `>=2.2,<2.6`. The tested pin is 2.2.6. Releases inside
  the range, including 2.3, 2.4, and 2.5, stay installable.
- ASE outside `>=3.29,<3.30`. The tested pin is 3.29.0.
- MolCrysKit outside `>=0.9.0,<0.11.0`. 0.9.0, 0.9.1 and 0.10.0 are verified
  and remain installable. The runtime gate accepts that range.
- Dash outside `>=2.18.2,<4.6` and Plotly outside `>=5,<8`. Those bounds
  are the declared extra ranges. The CI lock pins dash 4.5.0 and plotly
  7.1.0 inside them.
- Plotly.js other than 4.1.1 for the private gl3d fields in
  `frontend/assets/mattervis.js`. A different published
  `Plotly.version` skips those fields. The JavaScript gate is owned by
  the viewer assets; the Python range does not rewrite it.

`requirement(name)` in `mat_viewer.distribution.dependencies` returns
these ranges. `TESTED_PINS` records the CI lock versions.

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
