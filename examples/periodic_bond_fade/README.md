# Periodic bond fade (display-only)

With `--fade-periodic-bonds`, the structure drawn by `main` (the in-cell core,
including boundary replicas on the cell faces) is left unchanged and fully
opaque. The renderer adds only the outward periodic continuations: canonical
MolCrysKit bonds from a drawn atom to an image partner that lies outside the
reference cell `[0, 1]^3` and is not already drawn. Each added continuation
("outward stub") is opaque where it leaves the drawn core and fades along the
bond toward the outside.

The same rule is used in every periodic dimension:

- 1D chain: `-(fade left outward)-A-B-A-B-(fade right outward)-`
- 3D framework / MOF: outward stubs leave each cell face at the face-crossing
  termini (for the pcu mock, three stubs per corner node).

No existing bond is dimmed. MolCrysKit chemistry, connectivity, BondRecord
semantics, and scene site selection are unchanged.

Only bonds of a periodic component extend (per-site
`_periodic_component_rank >= 1`); a discrete molecule or ion beside a chain or
framework does not, even when its bond crosses a cell face. Each extension
follows the ordinary two-endpoint bond rules: no extension toward a hidden
atom (hidden hydrogens, `visible: false` atom groups), and its core-side
opacity is the ordinary bond opacity of the two endpoints (lower occupancy of
confirmed disorder, minor fade when either end is minor). The fade multiplies
that opacity.

## Toggle

Style / API keys (defaults keep today's look):

- `fade_periodic_bonds` (bool, default `false`) — add the outward extensions
- `periodic_bond_opacity` (float in `[0, 1]`, default `0.0`) — opacity at the
  outer tip of each outward extension; the core-side end is opaque

`RenderSpec` accepts the same two fields for the CPU raster and vector
(SVG / PDF) paths.

CLI:

```bash
mat-vis render structure.cif -o out.html --view unit_cell --fade-periodic-bonds
mat-vis render structure.cif -o out.html --view unit_cell --fade-periodic-bonds --periodic-bond-opacity 0.2
```

## Backends

- CPU raster: continuous per-pixel alpha ramp along each stub cylinder.
- CPU vector (SVG / PDF): each ramped stub cylinder is split into axial bands
  (`mat_viewer.render.cpu.ramp_bands`, same band count as the Plotly steps);
  every band is a filled path whose `fill-opacity` (SVG) or `/ca` fill alpha
  (PDF) is the raster ramp value at the band centre, so the export fades the
  same way as the PNG instead of writing opaque stubs.
- Plotly (HTML): stepped approximation (short pieces grouped by opacity),
  because Plotly traces carry one opacity each. Stub traces bake their
  resolved opacity, so the Plotly geometry cache keys every input they read
  (`mat_viewer.render.periodic_fade_cache.periodic_fade_cache_key`: the fade
  flag, `periodic_bond_opacity`, `disorder`, `major_opacity`,
  `minor_opacity`, `force_minor_fade`, `show_hydrogen`, `show_minor`, and
  atom-group opacity on the endpoints); changing any of them rebuilds the
  stubs instead of replaying stale ones.
- Wireframe / line strokes on the CPU: stepped approximation.
- GPU and Matplotlib backends cannot apply the alpha ramp; they omit the
  added stubs and record a plan warning instead of drawing them opaque.
- The array batch renderer has no bond records; `--fade-periodic-bonds`
  keeps the general renderer, and `--renderer batch` with it is rejected.

## Demo structures

| File | Role |
|------|------|
| `mof_pcu_framework.cif` | Synthetic cubic pcu framework: Zn nodes at the cell corners, O–C–C–O linkers along the 12 cube edges (rank 3) |
| `perovskite_1d_chain.cif` | Synthetic corner-sharing PbI6 octahedral chain along *c*; the cross-cell Pb–I–Pb link closes the chain through the periodic boundary (rank 1) |

Both are geometric fixtures, not published crystal structures. The stills use
`unit_cell` with boundary replicas (the default for periodic input).

## Reproduce stills (CPU raster, no Kaleido)

From the repository root:

```bash
python examples/periodic_bond_fade/render_demos.py
```

Writes fade off / on / side-by-side PNGs under `examples/periodic_bond_fade/assets/`:

- `mof_fade_off.png` / `mof_fade_on.png` / `mof_fade_compare.png`
- `perovskite_1d_fade_off.png` / `perovskite_1d_fade_on.png` / `perovskite_1d_fade_compare.png`
