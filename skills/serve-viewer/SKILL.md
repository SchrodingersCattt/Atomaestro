---
name: serve-viewer
description: "Use when launching the Atomaestro Dash browser viewer or preloading structures into the web service."
---

# Serve the browser viewer

Use the public `mat-vis serve` command to start the Dash viewer. Install the
`web` extra only when this service is requested:

```bash
python -m pip install "atomaestro[web]"
mat-vis capabilities --require web --json
mat-vis serve --cif structure.cif
```

In a source checkout, the extra is `python -m pip install -e ".[web]"`. If
`atomaestro` is already installed and meets the published minimum, add the
extra rather than running `pip install --upgrade` or `-U` against a
satisfying core install. Do not install `[all]` when `[web]` is enough.
`pip install -U matter-vis` is not the migration.

```bash
mat-vis serve --host 127.0.0.1 --port 50001 --cif a.cif --cif b.cif
mat-vis serve --input trajectory.extxyz --frame 0
```

Flags that exist today:

- `--host` (default `127.0.0.1`) and `--port` (default `50001`).
  A non-loopback host requires `ATOMAESTRO_API_TOKEN` (at least 32
  characters) in the environment. Once the token is set, every client,
  including a local browser or script, must present it.
  This command starts the Flask development server, not a production deployment;
- `--allow-external-presets` lets this process use preset paths outside
  `.local`. A request body cannot enable it;
- `--cif` (repeatable CIF preload) and `--input` (one supported
  structure or trajectory preload);
- `--input-format`, `--type-map`, and `--frame` for `--input`;
- `--structure` to limit the catalog to named structure(s);
- `--preset` for a preset JSON path (a relative path is resolved against
  the launch directory, and saving writes that same file);
- the same per-atom property-color flags as `mat-vis render`.

`--api-only` is reserved and is not a supported automation mode. Do not
treat it as a working headless API switch. The HTTP, WebSocket, and
`mat_viewer.create_app` surfaces are documented in
`docs/agents/dash_service.md`. Cached server-rendered image previews are
the Python `mat_viewer.render_preview` API in `docs/agents/preview_api.md`;
there is no `mat-vis preview` command.

For static figures, use `visualize-materials`. For bounded diagnosis
without starting Dash, use `inspect-structure`.
