"""Draw whole source molecules against their unit-cell environment with the CPU renderer."""

from __future__ import annotations

import argparse
import json
from itertools import combinations
from pathlib import Path

import mat_viewer.render as rendering
from mat_viewer.agent import load_structure
from mat_viewer.display.molecule_focus import (
    DEFAULT_DIRECTION,
    DEFAULT_OPACITY,
    ContextFade,
)
from mat_viewer.display.molecule_focus import focus_plan as build_focus_plan
from mat_viewer.render.cpu import render_png


def focus_plan(bundle, molecule_indices, **kwargs):
    """Keep the original example's source-index convenience API."""
    return build_focus_plan(
        bundle, molecule_indices, scope="molecule_indices", **kwargs
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--focus", type=int, nargs="+")
    selection.add_argument(
        "--instance", nargs="+", help="expand displayed IDs to whole source molecules"
    )
    opacity = parser.add_mutually_exclusive_group()
    opacity.add_argument(
        "--fade",
        type=float,
        nargs=4,
        metavar=("NEAR_A", "FAR_A", "NEAR_ALPHA", "FAR_ALPHA"),
    )
    opacity.add_argument("--context-opacity", type=float, default=DEFAULT_OPACITY)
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
    plan, details = build_focus_plan(
        bundle,
        args.focus or args.instance,
        scope="molecule_indices" if args.focus else "molecule",
        fade=ContextFade(*args.fade) if args.fade else None,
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
