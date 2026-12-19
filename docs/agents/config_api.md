# Atomaestro Config API

Atomaestro exposes a read-only built-in configuration plus a user TOML
override file. The built-in config owns Atomaestro rendering defaults
(style, colours, radii used by the renderer, selection highlight
colour, and cube rendering palettes). MolCrysKit chemistry defaults
remain MolCrysKit-owned; Atomaestro only exposes optional
`mck_overrides` fields and forwards them when explicitly set.

## Python

```python
from mat_viewer.config import CONFIG, element_color, reload_config

style = CONFIG.style.as_dict()
carbon = CONFIG.colors.get("elements", {})["C"]
carbon_hex = element_color("C")
legacy_cpk_carbon = element_color("C", theme="cpk")

reload_config()  # re-read the platform user config in this process
```

Importing `mat_viewer.config` does not read the user file. The first use of
`CONFIG`, `current_config()`, or a helper such as `element_color()` loads it.
`ATOMAESTRO_CONFIG` selects the file. `MATTERVIS_CONFIG` still works when
the new variable is unset. With neither variable set, the file is
`<user config>/atomaestro/config.toml` from `platformdirs`. On Linux that
is `$XDG_CONFIG_HOME/atomaestro/config.toml`, or
`~/.config/atomaestro/config.toml`. When the new file does not exist, the
contents of `~/.config/mattervis/config.toml` are copied there. A symlink
at the old path is followed and its target's bytes are copied. The old
file is left in place. A marker under the user data directory then
records the migration, and the old file is not copied or read again, so
`DELETE /config` returns built-in defaults rather than the legacy values.
If the copy cannot be written, no marker is recorded: the legacy file is
read, is not modified, and the next load retries the copy. See
[user state](../architecture/user-state.md#migration).

`CONFIG` is read-only. To change defaults, edit the TOML override file
or use the REST API below.

## Reload scope

`reload_config()` replaces the config object in the calling process.
`CONFIG_RELOAD_SCOPE` is `"process"`. Another process that already loaded
the file keeps its copy until that process calls `reload_config()`. There
is no file watcher and no shared memory. A dict returned earlier stays
stale. Two processes of the same user share the file, not the loaded
object. Two operating-system users do not share the file. The full limit
is `CONFIG_CROSS_PROCESS_LIMIT`.

`element_color(symbol)` resolves the canonical Atomaestro palette used by the
scene, publication, ORTEP, and terminal renderers. Charged labels such as
`Fe2+` are normalized before lookup. Pass `theme="cpk"` only when a cube or
orbital caller explicitly needs the historical CPK palette; the CPK theme has
no light variant and raises `ValueError` when `light=True`.

## REST

All endpoints live under `/api/v2`.

| Method | Path | Description |
|---|---|---|
| `GET` | `/config` | Return the effective config and source paths. |
| `GET` | `/config/colors/elements` | Return element and light element palettes. |
| `PATCH` | `/config` | Write a user override TOML and reload config. Body is a JSON object. |
| `DELETE` | `/config` | Delete the user override TOML and reload built-ins. The legacy MatterVis config is not copied back. |
| `POST` | `/config/reload` | Re-read the configured TOML path. |

Example:

```bash
curl -X PATCH http://localhost:50001/api/v2/config \
  -H 'Content-Type: application/json' \
  -d '{"style":{"atom_scale":1.15},"colors":{"selection_highlight":"#FFD24A"}}'
```

## Schema

Top-level sections:

- `style`: default render style keys, mirroring
  `mat_viewer.presets.DEFAULT_STYLE`. Builtin cube defaults are
  `isosurface_stride=2` and `isosurface_smooth=False`, the historical
  marching-cubes mesh. `prepare_render` uses them. Pass stride 1 and
  `isosurface_smooth=True` for the Taubin publication mesh.
  `build_figure` isosurface traces ignore smoothing and stay raw
  marching cubes. `style["material"]` remains `mesh` or `flat`; CPU
  Blinn–Phong presets are `surface_material`, not this field.
- `colors`: Atomaestro scene palette, radii, polyhedron auto-colours,
  and `selection_highlight`.
- `cube`: cube/orbital panel palette and radii.
- `mck_overrides`: optional MolCrysKit kwargs. `None` / absent means
  "use MolCrysKit default".

`mck_overrides.bond_scale` is the global MolCrysKit bonding coefficient used
when a caller does not pass `bond_scale=`. The default is `1.0`; it scales
calibrated radius-based cutoffs and explicit pair thresholds.

`mck_overrides.bond_thresholds` is a TOML-safe list of records, for example:

```toml
[[mck_overrides.bond_thresholds]]
elements = ["Zn", "N"]
cutoff = 2.5
```

Python callers may use tuple keys such as `{("Zn", "N"): 2.5}`. Explicit
pair thresholds are scaled by the selected `bond_scale` and are forwarded to
all canonical loaders, not only cube loading.

`mat_viewer.config.vdw_radius(symbol)` reads MolCrysKit's van der Waals table
directly (Bondi radii for the usual organic elements) and raises `ValueError`
for a symbol the table does not contain. `mat_viewer.config.atom_radius(symbol)`
is the reference radius every sphere representation scales
([atom radius policy](scene_api.md#atom-radius-policy)): the same van der
Waals value, with `D`/`T` mapped to hydrogen and a 2.0 Å fallback
(`UNTABULATED_REFERENCE_RADIUS_A`) for elements the table lacks. The built-in
`colors.atom_radius` table is that van der Waals table; a user-config
`colors.atom_radius = {"C": 1.9}` replaces the reference radius for the
elements it names (in Å, before the representation scale), and every other
element keeps the table value. It used to hold compact display radii (C 0.18,
H 0.16 Å); a user file that still sets such values now gets very small
spheres, held up by the bond-radius floor. `mck_overrides.vdw_radius_overrides`
is a bond-perception slot. It does not replace `vdw_radius()` and it does not
set drawn radii.

`mat_viewer.config.element_color(symbol)` is the canonical semantic resolver.
All renderers use its default `theme="canonical"` palette. The historical
bright cube/CPK values remain available only through the explicit
`element_color(symbol, theme="cpk")` opt-in; a backend must not select that
theme implicitly. The terminal UI converts the canonical RGB result to an
ANSI-256 code only at its output boundary.

Unknown keys are ignored so older Atomaestro builds can safely read
newer config files.
