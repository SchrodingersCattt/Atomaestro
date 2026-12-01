"""Offline access to the registry and its portable scientific archives."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def build_parser(subparsers):
    parser = subparsers.add_parser("science", help="Run a scientific workflow on immutable structure inputs.")
    parser.add_argument("capability", help="A capability name, or 'list' to discover parameter schemas.")
    parser.add_argument("source", nargs="?", type=Path)
    parser.add_argument("--target", type=Path, help="Second scientific input for a comparison, transfer or path.")
    params = parser.add_mutually_exclusive_group()
    params.add_argument("--params-json")
    params.add_argument("--params-file", type=Path)
    parser.add_argument("-o", "--output", type=Path, help="Export the manifest and companion files as one ZIP.")
    parser.add_argument("--json", action="store_true", dest="json_output")
    return parser


def main(args: argparse.Namespace):
    print(json.dumps(execute(args), ensure_ascii=False, indent=2))


def execute(args: argparse.Namespace, *, session=None, ref=None):
    from tempfile import TemporaryDirectory
    from shutil import copyfile
    from ..effects.session import EffectSession
    from .registry import describe
    from .service import ScientificWorkbench, import_file

    if args.capability == "list":
        result = describe()
    else:
        if ref is None and args.source is None:
            raise ValueError("a source structure is required")
        if args.output and args.output.suffix.lower() != ".zip":
            raise ValueError("the output archive must have the .zip extension")
        session = session or EffectSession()
        if ref is None:
            ref = import_file(session, args.source, structure_id="source")
        target = None
        if args.target:
            from ..structure.inspect import file_sha256
            target = import_file(session, args.target, structure_id="target-" + file_sha256(args.target))
        raw = args.params_file.read_text(encoding="utf-8") if args.params_file else args.params_json
        with TemporaryDirectory() as directory:
            board = ScientificWorkbench(session, directory)
            result = board.run(args.capability, ref, json.loads(raw) if raw else {}, target_ref=target)
            if args.output:
                from tempfile import NamedTemporaryFile
                with NamedTemporaryFile(dir=args.output.parent, delete=False) as output:
                    staged = Path(output.name)
                try:
                    copyfile(board.artifacts.path(result["artifact_id"]), staged)
                    staged.replace(args.output)
                finally:
                    staged.unlink(missing_ok=True)
    return result
