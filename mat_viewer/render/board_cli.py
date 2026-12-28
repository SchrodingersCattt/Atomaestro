"""``mat-vis board``: many structures on one interactive HTML page."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path, PurePath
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
            "Object keyed by card name: the file stem, or a longer name such as "
            "run1/POSCAR when stems repeat. Each value may hold title, caption "
            "and fields (an object of extra rows for the enlarged view)."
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
    for key, item in value.items():
        if not isinstance(item.get("fields"), (dict, type(None))):
            raise ValueError(f'--captions "{key}": fields must be a JSON object')
    return value


def _names(paths: list[Path]) -> list[str]:
    """Give each input the shortest name that no other input shares.

    A unique file stem is the name. Inputs with the same stem add parent
    folders, joined with "/". Those that also share a folder keep the suffix.
    """

    full, seen = [], set()
    for path in paths:
        # Links in the parent decide what ".." means; a linked file stays distinct.
        real = path.parent.resolve() / path.name
        if real in seen:
            raise ValueError(f"input given twice: {path}")
        seen.add(real)
        full.append(real if ".." in path.parts else path.absolute())
    stems = Counter(path.stem for path in full)
    folders = Counter((path.parent, path.stem) for path in full)

    def tail(path: Path, leaf: str, depth: int) -> str:
        parents = path.parent.parts
        return PurePath(*parents[max(len(parents) - depth, 0) :], leaf).as_posix()

    names = []
    for index, path in enumerate(full):
        if stems[path.stem] == 1:
            names.append(path.stem)
            continue
        leaf = "name" if folders[path.parent, path.stem] > 1 else "stem"
        for depth in range(len(path.parent.parts) + 1):
            name = tail(path, getattr(path, leaf), depth)
            if name not in stems and all(
                name != tail(other, getattr(other, leaf), depth)
                for position, other in enumerate(full)
                if position != index
            ):
                break
        names.append(name)
    shared = sorted(name for name, count in Counter(names).items() if count > 1)
    if shared:
        raise ValueError(f"inputs cannot be told apart by name: {', '.join(shared)}")
    return names


def _entry(path: Path, name: str, args: argparse.Namespace, words: dict[str, Any]) -> Any:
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
        title=str(words.get("title", name)),
        caption=str(words.get("caption", "")),
        fields={
            key: value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            for key, value in (words.get("fields") or {}).items()
        },
        scene=compact_scene(plan),
    )


def main(args: argparse.Namespace) -> None:
    """Run the command from parsed arguments."""

    if args.output.suffix.lower() != ".html":
        raise ValueError("board output must end in .html")
    captions = _captions(args.captions)
    names = _names(args.inputs)
    unknown = sorted(set(captions) - set(names))
    for key in unknown:
        matches = [name for path, name in zip(args.inputs, names) if path.stem == key]
        if len(matches) > 1:
            raise ValueError(
                f'--captions "{key}" matches several inputs; use {", ".join(matches)}'
            )
    if unknown:
        raise ValueError(f"--captions names no input: {', '.join(unknown)}")
    entries, failed = [], []
    for path, name in zip(args.inputs, names):
        try:
            entry = _entry(path, name, args, captions.get(name, {}))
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
