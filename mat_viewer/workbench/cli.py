"""Offline access to the registry and its portable scientific archives."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .cli_view import add_view_arguments


def build_parser(subparsers):
    parser = subparsers.add_parser("science", help="Run a scientific workflow on immutable structure inputs.")
    parser.add_argument("capability", help="A capability name, 'list' for all names, or 'describe NAME' for one parameter schema.")
    parser.add_argument("source", nargs="?", type=Path, help="Structure file, or the capability name after 'describe'.")
    parser.add_argument("--target", type=Path, help="Second scientific input for a comparison, transfer or path.")
    parser.add_argument("--sidecar", type=Path, help="Paired MolCrysKit JSON for inspect_periodic_bundle.")
    parser.add_argument("--repository", type=Path, help="Persistent directory for publishing and reusing scientific artifacts.")
    params = parser.add_mutually_exclusive_group()
    params.add_argument("--params-json")
    params.add_argument("--params-file", type=Path)
    parser.add_argument("-o", "--output", type=Path, help="Export the manifest and companion files as one ZIP.")
    add_view_arguments(parser)
    parser.add_argument("--report", type=Path, metavar="FILE", help="Write the complete report as JSON to FILE.")
    parser.add_argument("--json", action="store_true", dest="json_output")
    return parser


def main(args: argparse.Namespace):
    from .cli_view import brief, capability_lines, describe_one, select

    if args.capability == "list" and not args.json_output:
        print("\n".join(capability_lines()))
        return
    if args.capability == "describe":
        if args.source is None:
            raise ValueError("name a capability, for example 'mat-vis science describe validate'")
        print(json.dumps(describe_one(str(args.source)), ensure_ascii=False, indent=2))
        return
    result = execute(args)
    if args.report:
        args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.select:
        result = select(result, args.select)
    elif args.brief:
        print(json.dumps(brief(result), ensure_ascii=False))
        return
    print(json.dumps(result, ensure_ascii=False, indent=2))


def execute(args: argparse.Namespace, *, session=None, ref=None, fallback_source=None):
    from contextlib import nullcontext
    from tempfile import TemporaryDirectory
    from shutil import copyfile
    from pydantic import ValidationError

    from ..effects.session import EffectSession
    from .cli_view import parameter_message, resolve_name
    from .registry import capabilities, describe
    from .service import ScientificWorkbench, import_file

    if args.capability == "list":
        result = describe()
    else:
        args.capability = resolve_name(args.capability)
        if args.output and args.output.suffix.lower() != ".zip":
            raise ValueError("the output archive must have the .zip extension")
        session = session or EffectSession()
        raw = args.params_file.read_text(encoding="utf-8") if args.params_file else args.params_json
        parameters = json.loads(raw) if raw else {}
        if args.sidecar:
            if args.capability != "inspect_periodic_bundle" or args.source is None or parameters:
                raise ValueError("--sidecar requires inspect_periodic_bundle STRUCTURE and a JSON sidecar")
            from .periodic_bundles import uploaded_pair
            parameters = uploaded_pair(args.source, args.sidecar)
        elif args.capability == "inspect_periodic_bundle" and args.source is not None:
            raise ValueError("a structure file needs its matching MolCrysKit JSON; pass --sidecar FILE")
        elif ref is None and args.source is not None:
            ref = import_file(session, args.source, structure_id="source")
        elif ref is None and fallback_source is not None:
            spec = capabilities().get(args.capability)
            if spec and spec.needs_active_revision(parameters):
                session, ref = fallback_source()
        target = None
        if args.target:
            from ..structure.inspect import file_sha256
            target = import_file(session, args.target, structure_id="target-" + file_sha256(args.target))
        repository = getattr(args, "repository", None)
        with (nullcontext(repository) if repository is not None else TemporaryDirectory()) as directory:
            board = ScientificWorkbench(session, directory)
            try:
                result = board.run(args.capability, ref, parameters, target_ref=target)
            except ValidationError as error:
                raise ValueError(parameter_message(args.capability, error)) from error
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
