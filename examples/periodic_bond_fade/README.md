# Periodic bond fade (display-only)

Preview a display-only opacity fade for bonds whose MolCrysKit
`right_image_shift` is non-zero (cross-cell / lattice-image partners).
Intra-cell bonds stay at full opacity. Chemistry, connectivity, and
BondRecord semantics are unchanged.

## Toggle

Style / API keys (defaults keep today's look):

- `fade_periodic_bonds` (bool, default `false`) — turn the fade on
- `periodic_bond_opacity` (float in `[0, 1]`, default `0.35`) — multiplier for image-shift bonds

CLI:

```bash
mat-vis render structure.cif -o out.html --view unit_cell --fade-periodic-bonds
mat-vis render structure.cif -o out.html --view unit_cell --fade-periodic-bonds --periodic-bond-opacity 0.25
```

## Demo structures

| File | Role |
|------|------|
| `mof_pcu_framework.cif` | Synthetic cubic framework with face-crossing Zn–O contacts (rank ~3) |
| `perovskite_1d_chain.cif` | Synthetic 1D Pb–I chain with a cross-face link along *c* |

Both are geometric fixtures, not published crystal structures.

## Reproduce stills (CPU raster, no Kaleido)

From the repository root:

```bash
python examples/periodic_bond_fade/render_demos.py
```

Writes before/after (fade off / on) PNGs under `examples/periodic_bond_fade/assets/`:

- `mof_fade_off.png` / `mof_fade_on.png`
- `perovskite_1d_fade_off.png` / `perovskite_1d_fade_on.png`

Optional HTML previews via the CLI (requires a Plotly HTML write, no Kaleido):

```bash
mat-vis render examples/periodic_bond_fade/mof_pcu_framework.cif \
  -o /tmp/mof_fade_on.html --view unit_cell --fade-periodic-bonds --no-axes
mat-vis render examples/periodic_bond_fade/perovskite_1d_chain.cif \
  -o /tmp/perov_fade_on.html --view unit_cell --fade-periodic-bonds --no-axes
```
