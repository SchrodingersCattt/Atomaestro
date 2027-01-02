# Atomaestro: Atomistic Structure Visualization and Scientific Workbench

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python Version](https://img.shields.io/badge/python-3.10%2B-blue)](#)
[![PyPI](https://img.shields.io/pypi/v/atomaestro.svg)](https://pypi.org/project/atomaestro/)
[![CI](https://github.com/SchrodingersCattt/Atomaestro/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/SchrodingersCattt/Atomaestro/actions/workflows/ci.yml)

> **Package migration:** The GitHub project is **Atomaestro** (formerly MatterVis). The command stays `mat-vis`, and Python imports stay `mat_viewer`. For the renamed release, see [`atomaestro` on PyPI](https://pypi.org/project/atomaestro/). Do not install both full distributions in one environment. Details: [migration guide](docs/rebranding.md) and [issue #316](https://github.com/SchrodingersCattt/Atomaestro/issues/316).

## Overview

Atomaestro (formerly MatterVis) is a Python toolkit for deterministic,
publication-quality atomistic structure visualization and scientific analysis.
Its lightweight core renders PNG/PDF/SVG on the CPU; Plotly, Dash/Web APIs,
Textual, Cube isosurfaces, and animation encoders are optional frontends.
The scientific workbench uses MolCrysKit to inspect the source, generate
alternative structures, compare them in one camera and export the chosen
structure with its provenance. The same capabilities run from Dash, the
CLI, the terminal viewer and the scientific API.

## Scenes and scientific revisions

A **Scene** holds the camera, display settings and selection. A **scientific
revision** holds an immutable structure with its parent, operation and
provenance. Closing a Scene retains the scientific evidence. Undoing a
structural commit restores the previous revision. Undoing a tab closure
reopens its view.

From this checkout, install `python -m pip install -e ".[web]"` and open a
CIF with `mat-vis serve --cif structure.cif`. In **Operations → Resolve
disorder**, generate candidates, compare two orientations, then commit one
and export its CIF and provenance. For the other tasks, open **Scientific
workbench** or run `mat-vis science list --json` to inspect their parameters.
The [reference workflows](docs/architecture/scientific-workbench.md) include
synthetic inputs and the scientific checks used to verify the results.

Workflows may opt into the small in-memory
[Structure Catalog API](docs/agents/extensions_api.md#optional-structure-catalog)
to retain inputs and derived snapshots independently of open Scenes. It adds no
panel or canvas and no automatic persistence. Existing external revision stores
can use the revision/write APIs directly without adopting the catalog.

## Key Features

- **ASCII-first chemistry TUI** — A non-visual model can rotate the projected structure, select stable atom IDs, traverse bonds, and read MolCrysKit names, line notation, CIP descriptors, crystal enantiomer composition, warnings, and evidence without treating JSON as the primary observation
- **Stateful agent sessions** — Python and JSONL callers can choose each next semantic camera or selection action from the latest deterministic Unicode or ASCII-7 observation without driving a browser or PTY
- **Agent-ready CLI** — Explicit subcommands separate bounded diagnosis (`inspect`), scientific analysis and construction (`science`), structural commits (`operate`), skill discovery (`skills`), dependency preflight (`capabilities`), browser-free static output (`render`), Web service (`serve`), and terminal interaction (`tui`)
- **Bundled Agent Skills** — `mat-vis skills list|show|tree` exposes progressive, read-only access to the shipped skill entrypoints and references, and `mat-vis skills install .claude/skills` copies them into an agent's skills directory
- **Browser Viewer** — Drag-and-drop CIF upload and interactive 3D display with `Mesh3d` atoms and bonds. `Scatter3d` fast rendering is used only when explicitly selected; atom count never changes the representation
- **Coordination Topology** — Automatic coordination-number detection via the nearest-neighbour gap, continuous shape measure (CShM) classification against 12 ideal polyhedra (CN 4–12), planarity RMS, and prism/antiprism twist analysis
- **Publication Export** — The base CPU backend renders PNG with per-pixel depth handling and emits true-vector PDF/SVG from the same backend-neutral geometry. Cube journal figures use that CPU export: Taubin-smoothed isosurfaces at stride 1. `build_cube_figure` is a raw marching-cubes preview, not that publication mesh
- **Multi-Panel Figures** — `uniform_viewport(scenes)` stamps a shared world-cube on any list of scenes so every `build_figure` call emits at the same physical length per pixel
- **Composable 3-D geometry**: validated Cartesian meshes, lattice/HKL-aligned through-cylinders, and bounded implicit surfaces use the depth-tested Mesh3d path.
- **Automation API** — REST + WebSocket endpoints on the same Flask server; drive the viewer from notebooks, agents, or subprocesses
- **Zero Catalog Required** — Ships with a bundled DAP-4.cif so `mat-vis serve` works out of the box

<p align="center">
  <img src="docs/images/feature_combined.png" width="960"><br>
  <em>Caffeine disorder with occupancy drawn as opacity on atoms and bonds, DAP-7 with one highlighted A and one highlighted B perchlorate hull, and a mock nitrate displacement on PETN.</em>
</p>

## Installation

The command is `mat-vis`. Imports remain `mat_viewer`. This repository's
distribution name is `atomaestro`. See the [migration guide](docs/rebranding.md).

### From PyPI

The renamed release is `atomaestro` 0.0.7 on PyPI. Use a new environment
or uninstall the legacy `matter-vis` package first:

```bash
python -m pip uninstall -y matter-vis
python -m pip install atomaestro
```

The old distribution owns the same `mat_viewer` package and `mat-vis`
script. Do not install both in one environment. Upgrading `matter-vis`
does not migrate to the new package.

### From source (development)

```bash
git clone https://github.com/SchrodingersCattt/Atomaestro.git
cd Atomaestro
pip install -e .
```

All dependencies are declared in `pyproject.toml`; `requires-python = ">=3.10"`.
Install only the frontend the requested output needs:

| Extra | Adds |
|---|---|
| base | CPU 3D and Matplotlib 2D PNG/PDF/SVG, inspection, ORTEP, rings, and polyhedra |
| `[plotly]` | Interactive Plotly/WebGL HTML |
| `[plotly-export]` | Plotly + Kaleido static export |
| `[web]` | Dash, REST, WebSocket, compression, and Plotly |
| `[tui]` | Textual terminal UI |
| `[cube]` | Cube input inspection and isosurfaces |
| `[vtk]` | PyVista offscreen cube figures |
| `[animation]` | GIF/MP4 encoders |
| `[all]` | Every optional frontend |
| `[test]` | Test tools |

Browser screenshots and the Web UI's default static export combine `[web]`
with `[plotly-export]`. Ask the resolver for the exact combined command:

```bash
mat-vis capabilities --require web-screenshot --json
mat-vis capabilities --require static-web-export --json
```

MolCrysKit is required and is the only chemistry structure source. Atomaestro
does not fall back to private MolCrysKit fields or local chemistry heuristics.
Extended versus molecular presentation comes from
``MolecularCrystal.get_connectivity_report()``. Ball-and-stick strokes both
``covalent`` and ``coordination`` edges from ``BondRecord.role``; ball and
space-filling do not draw those sticks. This checkout requires
``molcrys-kit[desktop]>=0.11.2,<0.12.0`` for that contract.

## Quick Start

### CLI — one-liner from CIF to figure

The command is `mat-vis`. Render a crystal structure:

```bash
# Primary terminal observation and chemistry inspection
mat-vis tui structure.cif
# Large molecular cells start with a readable molecule/framework overview;
# force an atom-level view when a local geometry needs every site
mat-vis tui structure.cif --no-interaction --level atom

# Stateful online agent session (one JSON action per stdin line)
printf '%s\n' '{"action":"observe"}' '{"action":"close"}' | \
  mat-vis tui structure.cif --session-format jsonl --charset ascii7

# PNG with default ball-and-stick style
mat-vis inspect structure.cif --json
mat-vis render structure.cif -o figure.png --backend cpu --check --json
mat-vis render structure.cif -o figure.png --backend cpu --json

# CPU-only surface preset. metal and glass are rejected. Plotly and GPU reject non-matte presets.
mat-vis render structure.cif -o plastic.png --backend cpu \
  --surface-material hard_plastic --renderer general

# Optional native offscreen GPU PNG (explicit; no CPU fallback).
python -m pip install "atomaestro[gpu]"
# This source checkout: python -m pip install -e ".[gpu]"
mat-vis capabilities --require gpu --json
mat-vis render structure.cif -o figure-gpu.png --backend gpu --json

# True projected 2D ball-and-stick (Matplotlib; no 3D lighting)
mat-vis render structure.cif -o figure-2d.png --backend matplotlib --json \
  --view unit_cell --style ball_stick --camera-axis c --orthogonal

# PDF, full unit cell, ORTEP hatch marks over flat-shaded ellipsoids
mat-vis render structure.cif -o figure.pdf \
  --backend cpu --view unit_cell --style ortep --shading flat \
  --ortep-mode ortep_hatch --missing-adp-policy error

# Interactive HTML for supplementary information
mat-vis render structure.cif -o si_figure.html --backend plotly \
  --show-hydrogen --show-labels

# Launch the interactive browser viewer (Dash >=2.18.2,<4.6 and Plotly >=5,<8).
python -m pip install "atomaestro[web]"
# This source checkout: python -m pip install -e ".[web]"
mat-vis serve --cif structure.cif
```

See [`docs/cli.md`](docs/cli.md) for the full flag reference and common recipes.

### Python API — programmatic control

```python
from mat_viewer.agent import load_structure, prepare_render, render
from mat_viewer.render.contracts import RenderSpec, ViewSpec

structure = load_structure("scripts/data/DAP-4.cif")
plan = prepare_render(
    structure,
    view=ViewSpec(display="unit_cell"),
    render_spec=RenderSpec(backend="cpu", width=900, height=720),
)
result = render(plan, output="dap4.svg", backend="cpu")
```

## Command Line Interface

Installing `atomaestro` provides the `mat-vis` command. There is no second command. The CLI is self-documenting;
use `--help` at any level to see the exact arguments:

```bash
mat-vis --help
mat-vis inspect --help
mat-vis capabilities --help
mat-vis render --help
mat-vis serve --help
mat-vis tui --help
mat-vis skills --help
mat-vis skills list --json
mat-vis skills show visualize-materials --file references/quickstart.md
```

The main subcommands cover:

- `mat-vis tui ...` — ASCII structure observation, deterministic atom selection, and chemistry inspector for non-visual agents
- `mat-vis inspect ... --json` — optional bounded structure/source metadata for programmatic callers
- `mat-vis capabilities ... --json` — availability and exact install commands
- `mat-vis science ...` — run a typed scientific task and export its evidence and structure files
- `mat-vis operate disorder-candidates ...` — preview realizations and explicitly select one for export
- `mat-vis render ...` — render atomistic structures and trajectories from CIF, Cube, VASP, XYZ, ASE, and LAMMPS inputs to PNG/PDF/SVG/HTML/GIF/MP4
- `mat-vis serve ...` — launch the interactive Dash browser viewer with drag-and-drop CIF upload, topology analysis, and REST + WebSocket API

## Documentation

| You are… | Start here |
|---|---|
| **Understanding the design** | [Architecture](docs/architecture.md) |
| **Using the library** | [API Reference](docs/agents/) · [CLI Reference](docs/cli.md) |
| **AI agent (calling Atomaestro)** | [Caller API Contracts](docs/agents/) |
| **AI agent (modifying code)** | [AGENTS.md](AGENTS.md) · [Developer Notes](docs/dev-notes.md) |
| **Contributing** | [CONTRIBUTING.md](CONTRIBUTING.md) |
| **Topology scores** | [Scores Reference](docs/scores.md) |

[`mat_viewer/`](mat_viewer/) — source code · [`scripts/`](scripts/) — runnable demo scripts · [`docs/`](docs/) — full documentation

## License

This project is licensed under the MIT License — see the [LICENSE](LICENSE) file for details.
