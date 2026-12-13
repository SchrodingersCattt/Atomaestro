"""Draw whole source molecules against their unit-cell environment with the CPU renderer."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, replace
from itertools import combinations
from math import dist
from pathlib import Path

import mat_viewer.render as rendering
from mat_viewer.agent import load_structure
from mat_viewer.effects.refs import StructureRef
from mat_viewer.effects.snapshot import snapshot_from_crystal
from mat_viewer.loader import build_bundle_scene
from mat_viewer.render.camera import CameraTransform
from mat_viewer.render.cpu import render_png
from mat_viewer.render.picking import atom_instance_id, disorder_part_label
from mat_viewer.scene.periodic import source_image_identity

DEFAULT_DIRECTION = (0, 8, 3)
DEFAULT_OPACITY = 0.45


def _selector(scene, molecule_indices):
    selected = tuple(molecule_indices)
    if not selected or any(type(i) is not int or i < 0 for i in selected):
        raise ValueError("select one or more nonnegative integer molecule indices")
    atoms = scene["draw_atoms"]
    if any(
        a.get("_periodic_component_rank") != 0 or a.get("_source_molecule_index") is None
        for a in atoms
    ):
        raise ValueError("this example requires finite molecules with known rank zero")
    focus = set(selected)
    missing = focus - {a["_source_molecule_index"] for a in atoms}
    if missing:
        raise ValueError(f"unknown source molecule indices {sorted(missing)}")
    endpoints = {b[key] for b in scene["bonds"] for key in ("i", "j")}
    for i, atom in enumerate(atoms):
        if i not in endpoints and atom["_source_molecule_index"] not in focus:
            raise ValueError("wireframe would omit an isolated context atom")
    return {"molecule_indices": sorted(focus)}


def _anchors(scene, plan):
    atoms = scene["draw_atoms"]
    camera = CameraTransform(plan.camera, plan.width, plan.height)
    projected = camera.project_world([a["cart"] for a in atoms])
    anchors = {}
    for i, atom in enumerate(atoms):
        instance = atom_instance_id(atom)
        identity = source_image_identity(atom, scene["_canonical_source_atoms"], i)
        if identity is None or instance in anchors:
            raise ValueError("missing or ambiguous periodic site identity")
        anchors[instance] = {
            "site_id": atom["_mck_atom_id"],
            "molecule_index": atom["_source_molecule_index"],
            "image": identity[1],
            "assembly": atom.get("da"),
            "part": disorder_part_label(atom),
            "occupancy": atom["occ"],
            "world_A": atom["cart"].tolist(),
            "xy_px": projected.xy[i].tolist(),
        }
    return anchors


def focus_plan(
    bundle,
    molecule_indices,
    *,
    context_opacity=DEFAULT_OPACITY,
    width=720,
    height=720,
    direction=DEFAULT_DIRECTION,
):
    """Return a single-view plan and a source-to-pixel map for a loaded molecular crystal."""
    if not 0 <= context_opacity <= 1:
        raise ValueError("context_opacity must be in [0, 1]")
    scene = build_bundle_scene(
        bundle,
        display_mode="unit_cell",
        include_boundary_replicas=True,
        include_minor=True,
    )
    focus = _selector(scene, molecule_indices)
    plan = rendering.prepare_render(
        scene,
        render=rendering.RenderSpec(
            width=width,
            height=height,
            show_cell=False,
            disorder="opacity",
            atom_scale=3.4,
            bond_radius=0.09,
        ),
        atom_groups=[
            {"selector": {"all": True}, "style": "wireframe"},
            {"selector": focus, "style": "ball_stick"},
        ],
        bond_groups=[
            {"selector": {"all": True}, "style": "wireframe", "radius_scale": 5.0},
            {"selector": focus, "style": "stick", "radius_scale": 1.0},
        ],
    )
    # Group opacity replaces the disorder weight. Multiplying the resolved
    # wireframe alpha keeps both endpoint colours and every occupancy factor.
    primitives = tuple(
        replace(p, rgba=(*p.rgba[:3], p.rgba[3] * context_opacity))
        if isinstance(p, rendering.LinePrimitive) and p.metadata.get("kind") == "bond"
        else p
        for p in plan.primitives
    )
    # Structure-only plans use a bounding sphere that holds for any direction.
    fitted = plan.camera
    view = rendering.CameraSpec.looking_along(
        direction,
        target=fitted.target,
        distance=dist(fitted.position, fitted.target),
        near=fitted.near,
        far=fitted.far,
        ortho_scale=fitted.ortho_scale,
    )
    viewport = replace(plan.viewports[0], primitives=primitives, camera=view)
    plan = replace(plan, viewports=(viewport,))
    snapshot = snapshot_from_crystal(bundle.crystal, ref=StructureRef("source", 1))
    return plan, {
        "structure_fingerprint": snapshot.fingerprint,
        "focus": focus,
        "context_opacity": context_opacity,
        "image_size_px": [width, height],
        "camera": asdict(plan.camera),
        "px_per_angstrom": height / (2 * plan.camera.ortho_scale),
        "anchors": _anchors(scene, plan),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--focus", type=int, nargs="+", required=True)
    parser.add_argument("--context-opacity", type=float, default=DEFAULT_OPACITY)
    parser.add_argument("--direction", type=float, nargs=3, default=DEFAULT_DIRECTION)
    args = parser.parse_args(argv)
    if args.output.suffix.lower() != ".png":
        parser.error("output must be a PNG")
    anchors = args.output.with_suffix(".anchors.json")
    projection = args.output.with_suffix(".projection.json")
    paths = [args.input, args.output, anchors]
    if hasattr(rendering, "write_projection_sidecar"):
        paths.append(projection)
    for a, b in combinations(paths, 2):
        if a.resolve() == b.resolve() or (a.exists() and b.exists() and a.samefile(b)):
            parser.error("input, PNG and sidecars must have distinct paths")
    bundle = load_structure(args.input, frame=0).frames[0].bundle
    plan, details = focus_plan(
        bundle,
        args.focus,
        context_opacity=args.context_opacity,
        direction=args.direction,
    )
    result = render_png(plan, args.output)
    details.update(
        plan_sha256=result.plan_sha256,
        output_sha256=result.output_sha256,
        warnings=plan.warnings,
    )
    if hasattr(rendering, "write_projection_sidecar"):
        rendering.write_projection_sidecar(plan, projection)
    anchors.write_text(
        json.dumps(details, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
