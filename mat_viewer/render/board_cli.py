"""``mat-vis board``: many structures on one interactive HTML page."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_STYLES = ("ball_stick", "ball", "space_filling", "stick")


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.description = (
        "Write one self-contained HTML page with a card for every structure. "
        "Drag a card to rotate it, click it to enlarge it, and switch the page "
        "between shaded and flat drawing."
    )
    parser.add_argument("inputs", nargs="+", type=Path, metavar="INPUT", help="Structure files.")
    parser.add_argument("-o", "--output", required=True, type=Path, help="Output .html path.")
    parser.add_argument("--title", default="Structures", help="Page title.")
    parser.add_argument(
        "--captions",
        type=Path,
        default=None,
        metavar="JSON",
        help=(
            "Object keyed by file stem. Each value may hold title, caption and "
            "fields (an object of extra rows for the enlarged view)."
        ),
    )
    parser.add_argument(
        "--view",
        choices=("formula_unit", "unit_cell", "asymmetric_unit", "cluster"),
        default="unit_cell",
        help="Display mode (default: unit_cell; cluster for non-periodic input).",
    )
    parser.add_argument("--style", choices=_STYLES, default="ball_stick")
    parser.add_argument(
        "--shading",
        choices=("smooth", "flat"),
        default="smooth",
        help="Drawing the page opens with; the reader can switch it.",
    )
    parser.add_argument("--no-hydrogen", action="store_false", dest="show_hydrogen")
    parser.add_argument("--no-boundary-replicas", action="store_false", dest="boundary_replicas")
    parser.add_argument(
        "--skip-errors",
        action="store_true",
        help="Report a structure that cannot be drawn and go on with the others.",
    )


def _captions(path: Path | None) -> dict[str, Any]:
    if path is None:
        return {}
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or not all(isinstance(item, dict) for item in value.values()):
        raise ValueError("--captions must be a JSON object of objects")
    return value


def _entry(path: Path, args: argparse.Namespace, words: dict[str, Any]) -> Any:
    from ..agent import load_structure, prepare_render
    from ..structure.inspect import is_nonperiodic_structure
    from .contracts import RenderSpec, ViewSpec
    from .structure_board import (
        BOARD_CYLINDER_SIDES,
        BOARD_SPHERE_DETAIL,
        BoardEntry,
        compact_scene,
    )

    structure = load_structure(path)
    display = "cluster" if is_nonperiodic_structure(structure) else args.view
    plan = prepare_render(
        structure,
        view=ViewSpec(display=display, include_boundary_replicas=args.boundary_replicas),
        render_spec=RenderSpec(
            representation=args.style,
            show_hydrogen=args.show_hydrogen,
            sphere_detail=BOARD_SPHERE_DETAIL,
            cylinder_sides=BOARD_CYLINDER_SIDES,
        ),
    )
    return BoardEntry(
        title=str(words.get("title", path.stem)),
        caption=str(words.get("caption", "")),
        fields=dict(words.get("fields") or {}),
        scene=compact_scene(plan),
    )


def main(args: argparse.Namespace) -> None:
    """Run the command from parsed arguments."""

    if args.output.suffix.lower() != ".html":
        raise ValueError("board output must end in .html")
    captions = _captions(args.captions)
    stems = [path.stem for path in args.inputs]
    unknown = sorted(set(captions) - set(stems))
    if unknown:
        raise ValueError(f"--captions names no input: {', '.join(unknown)}")
    entries, failed = [], []
    for path in args.inputs:
        try:
            entry = _entry(path, args, captions.get(path.stem, {}))
        except Exception as exc:
            if not args.skip_errors:
                raise ValueError(f"{path}: {exc}") from exc
            failed.append(path)
            print(f"skipped {path}: {exc}", file=sys.stderr)
            continue
        entries.append(entry)
        if entry.scene["omitted"]:
            parts = ", ".join(f"{count} {kind}" for kind, count in entry.scene["omitted"].items())
            print(f"{path}: not drawn on a board: {parts}", file=sys.stderr)
    from .structure_board import write_board

    target = write_board(args.output, entries, title=args.title, shading=args.shading)
    size = target.stat().st_size
    print(f"Wrote {target} ({len(entries)} structures, {size:,} bytes, {len(failed)} skipped)")
