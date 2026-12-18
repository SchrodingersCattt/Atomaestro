"""Render before/after stills for periodic-bond fade demos.

Uses the CPU raster path so Kaleido is not required. Run from the repo root:

    python examples/periodic_bond_fade/render_demos.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from mat_viewer.loader import build_bundle_scene
from mat_viewer.loader.structure_input import load_structure_input
from mat_viewer.render.contracts import CameraSpec
from mat_viewer.render.cpu.raster import render_rgba
from mat_viewer.render.planning import prepare_render

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"
ASSETS.mkdir(exist_ok=True)

DEMOS = (
    ("mof_pcu_framework.cif", "mof", (18.0, 14.0, 12.0), 14.0),
    ("perovskite_1d_chain.cif", "perovskite_1d", (16.0, 10.0, 4.0), 16.0),
)


def _render(path: Path, *, fade: bool, camera_position, ortho_scale: float) -> np.ndarray:
    loaded = load_structure_input(path)
    scene = build_bundle_scene(
        loaded.frames[0].bundle,
        display_mode="unit_cell",
        show_hydrogen=True,
        include_boundary_replicas=True,
    )
    center = np.mean([atom["cart"] for atom in scene["draw_atoms"]], axis=0)
    camera = CameraSpec(
        position=tuple(float(v) for v in np.asarray(camera_position, dtype=float)),
        target=tuple(float(v) for v in center),
        up=(0.0, 0.0, 1.0),
        projection="orthographic",
        ortho_scale=ortho_scale,
        near=0.1,
        far=80.0,
    )
    plan = prepare_render(
        scene,
        camera=camera,
        render={
            "width": 720,
            "height": 560,
            "scale": 2,
            "representation": "ball_stick",
            "show_cell": True,
            "show_axes": False,
            "show_labels": False,
            "background": (1.0, 1.0, 1.0, 1.0),
            "fade_periodic_bonds": fade,
            "periodic_bond_opacity": 0.0,
        },
    )
    return render_rgba(plan)


def main() -> None:
    for filename, stem, camera, ortho_scale in DEMOS:
        path = HERE / filename
        panels = {}
        for fade, tag in ((False, "off"), (True, "on")):
            rgba = _render(
                path, fade=fade, camera_position=camera, ortho_scale=ortho_scale
            )
            panels[tag] = rgba
            out = ASSETS / f"{stem}_fade_{tag}.png"
            Image.fromarray(rgba, mode="RGBA").save(out)
            print(f"wrote {out} ({out.stat().st_size} bytes)")
        compare = np.concatenate([panels["off"], panels["on"]], axis=1)
        out = ASSETS / f"{stem}_fade_compare.png"
        Image.fromarray(compare, mode="RGBA").save(out)
        print(f"wrote {out} ({out.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
