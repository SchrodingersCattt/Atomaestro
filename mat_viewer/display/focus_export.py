"""Replay a molecular focus JSON specification on one or two input structures."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import replace
from importlib.resources import files
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from mat_viewer.render.compass_overlay import lattice_compass_metadata
from mat_viewer.render.cpu import render_png

from .molecule_focus import ContextFade, focus_views

_PREVIEW_NOTE = "Interactive preview only. Use the PNG for scale, bounds and anchors."


def interactive_figure(plan):
    """Adapt the same resolved primitives to Plotly, excluding static paper marks."""
    from mat_viewer.render.plotly import build_figure

    views = tuple(
        replace(
            v,
            primitives=tuple(
                p for p in v.primitives if p.metadata.get("kind") != "scale_bar"
            ),
        )
        for v in plan.viewports
    )
    figure = build_figure(replace(plan, viewports=views), interactive=True)
    figure.update_layout(
        meta={"focus_mode": plan.metadata["mode"], "plan_sha256": plan.fingerprint()}
    )
    figure.add_annotation(
        text=_PREVIEW_NOTE,
        xref="paper",
        yref="paper",
        x=0.5,
        y=0,
        showarrow=False,
        bgcolor="white",
        font={"size": 11},
    )
    # Keep the same axis units on both paired scenes, including after orbit.
    # Plotly rescales gl3d at the browser aspect ratio, so this is not a
    # final-PNG transform. Preserve the relative zoom of a detail view.
    radii = []
    for i in range(len(views)):
        scene = figure.layout["scene" if i == 0 else "scene2"]
        radii.append((scene.xaxis.range[1] - scene.xaxis.range[0]) / 2)
    for i, v in enumerate(views):
        scene = figure.layout["scene" if i == 0 else "scene2"]
        radius = max(radii) if plan.metadata["mode"] == "paired" else radii[i]
        for name, c in zip("xyz", v.camera.target, strict=True):
            scene[name + "axis"].range = [c - radius, c + radius]
        zoom = radius / v.camera.ortho_scale
        scene.aspectmode = "manual"
        scene.aspectratio = {"x": zoom, "y": zoom, "z": zoom}
        eye = np.subtract(v.camera.position, v.camera.target)
        scene.camera.eye = dict(zip("xyz", eye / np.linalg.norm(eye) * 2, strict=True))
    for trace, p in zip(
        figure.data, (p for v in views for p in v.primitives), strict=True
    ):
        trace.meta = {
            **trace.meta,
            "instances": p.metadata.get("instances", ()),
            "focus": p.metadata.get("focus"),
            "state": p.metadata.get("state"),
        }
    return figure


def _html(plan):
    from mat_viewer.render.html_export import (
        interactive_helper_script,
        stamp_display_style,
    )

    figure = interactive_figure(plan)
    stamp_display_style(figure, plan)
    link = (
        files("mat_viewer.render")
        .joinpath("assets", "focus_cameras.js")
        .read_text(encoding="utf-8")
    )
    return figure.to_html(
        full_html=True,
        include_plotlyjs=True,
        include_mathjax=False,
        div_id="molecular-focus",
        config={"responsive": True},
        post_script=[interactive_helper_script(), link],
    )


def _key(plan, panel, path):
    view = next(v for v in plan.viewports if v.semantic_id == panel["viewport"])
    size = panel["direction_key"]["size_px"]
    compass = lattice_compass_metadata(panel["lattice_A"])
    key = replace(
        plan,
        width=size,
        height=size,
        background=(1, 1, 1, 0),
        viewports=(replace(view, rect=(0, 0, 1, 1), primitives=()),),
        metadata={"lattice_compass": compass},
    )
    render_png(key, path)


def _publish(stage, outputs):
    """Replace completed files in order and roll back ordinary rename failures."""
    backup = stage / "previous"
    backup.mkdir()
    for path in outputs:
        if path.exists():
            shutil.copy2(path, backup / path.name)
            shutil.copymode(path, stage / path.name)
    published = []
    try:
        for path in outputs:
            (stage / path.name).replace(path)
            published.append(path)
    except OSError:
        for path in reversed(published):
            old = backup / path.name
            if old.exists():
                old.replace(path)
            else:
                path.unlink()
        raise


def export_focus(
    inputs, spec, output, *, interactive=False, keys=False, spec_path=None
):
    """Export a PNG, replayable JSON sidecar and optional offline HTML and keys."""
    from mat_viewer.agent import load_structure

    paths = [Path(p) for p in inputs]
    if len(paths) not in (1, 2):
        raise ValueError("expected one or two structures")
    output = Path(output)
    if output.suffix.lower() != ".png":
        raise ValueError("focus output must be a CPU PNG")
    sidecar = output.with_suffix(".anchors.json")
    html = output.with_suffix(".html")
    options = dict(spec)
    if options.get("fade") is not None:
        options["fade"] = ContextFade(**options["fade"])
    bundles = [load_structure(path, frame=0).frames[0].bundle for path in paths]
    plan, details = focus_views(*bundles, **options)
    key_paths = (
        [output.with_suffix(f".key-{i}.png") for i in range(len(details["panels"]))]
        if keys
        else []
    )
    outputs = [output, *key_paths]
    if interactive:
        outputs.append(html)
    outputs.append(sidecar)
    if spec_path is not None:
        paths.append(Path(spec_path))
    for a, b in [*combinations(outputs, 2), *((a, b) for a in outputs for b in paths)]:
        if a.resolve() == b.resolve() or (a.exists() and b.exists() and a.samefile(b)):
            raise ValueError("output paths must be distinct from each other and inputs")
    for path in outputs:
        if path.is_symlink() or (
            path.exists()
            and (
                not path.is_file()
                or not path.stat().st_mode & 0o222
                or not os.access(path, os.W_OK)
            )
        ):
            raise ValueError(f"expected a writable regular output file: {path}")
    output.parent.mkdir(parents=True, exist_ok=True)
    document = _html(plan) if interactive else None
    details.update(spec=spec, image_size_px=[plan.width, plan.height], backend="cpu")
    if document:
        details["interactive"] = {"backend": "plotly", "limitation": _PREVIEW_NOTE}
    with TemporaryDirectory(dir=output.parent, prefix=".focus-") as directory:
        stage = Path(directory)
        result = render_png(plan, stage / output.name)
        details["output_sha256"] = result.output_sha256
        if document:
            (stage / html.name).write_text(document, encoding="utf-8")
        for panel, path in zip(details["panels"], key_paths):
            _key(plan, panel, stage / path.name)
        (stage / sidecar.name).write_text(
            json.dumps(details, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
        _publish(stage, outputs)
    return details


def add_arguments(parser):
    """Register the mat-vis focus subcommand."""
    parser.add_argument("inputs", nargs="+", type=Path)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument(
        "--focus",
        type=int,
        nargs="+",
        help="Source molecule indices for an overview and detail pair",
    )
    selection.add_argument(
        "--spec",
        type=Path,
        help="JSON specification or a previous .anchors.json with spec",
    )
    parser.add_argument("-o", "--output", required=True, type=Path)
    parser.add_argument("--html", action="store_true", help=_PREVIEW_NOTE)
    parser.add_argument(
        "--keys",
        action="store_true",
        help="export independent transparent direction keys",
    )


def run_focus(args):
    """Run a saved specification or bootstrap one from source indices."""
    if args.spec is None:
        from mat_viewer.agent import load_structure
        from mat_viewer.effects.refs import StructureRef
        from mat_viewer.effects.snapshot import snapshot_from_crystal

        if len(args.inputs) != 1:
            raise ValueError("use --spec for paired inputs")
        bundle = load_structure(args.inputs[0], frame=0).frames[0].bundle
        revision = snapshot_from_crystal(
            bundle.crystal, ref=StructureRef("source", 1)
        ).fingerprint
        spec = {
            "mode": "detail",
            "scope": "molecule_indices",
            "targets": args.focus,
            "revisions": [revision],
        }
    else:
        raw = json.loads(args.spec.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("expected a focus specification object")
        spec = raw.get("spec", raw)
    return export_focus(
        args.inputs,
        spec,
        args.output,
        interactive=args.html,
        keys=args.keys,
        spec_path=args.spec,
    )
