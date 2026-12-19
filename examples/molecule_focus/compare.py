"""Render two mapped molecular structures at one physical scale."""

import argparse
import json
from pathlib import Path

from mat_viewer.agent import load_structure
from mat_viewer.display.molecule_focus import ContextFade, paired_focus_plan
from mat_viewer.render.cpu import render_png


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("left", "right", "mapping", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--fade", type=float, nargs=4)
    args = parser.parse_args(argv)
    sidecar = args.output.with_suffix(".anchors.json")
    if args.output.suffix.lower() != ".png":
        parser.error("output must be a PNG")
    inputs = [args.left, args.right, args.mapping]
    for a, b in [(src, out) for src in inputs for out in (args.output, sidecar)] + [
        (args.output, sidecar)
    ]:
        if a.resolve() == b.resolve() or (a.exists() and b.exists() and a.samefile(b)):
            parser.error("outputs must be distinct from each other and inputs")
    mapping = json.loads(args.mapping.read_text(encoding="utf-8"))
    plan, details = paired_focus_plan(
        *(load_structure(p, frame=0).frames[0].bundle for p in inputs[:2]),
        revisions=mapping["revisions"],
        pairs=mapping["pairs"],
        pair_scope=mapping.get("pair_scope", "instance"),
        fade=ContextFade(*args.fade) if args.fade else None,
    )
    result = render_png(plan, args.output)
    details.update(output_sha256=result.output_sha256, warnings=plan.warnings)
    sidecar.write_text(
        json.dumps(details, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
