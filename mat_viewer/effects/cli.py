"""``mat-vis operate`` command.

``build-supercell`` is the structural supercell. There is no
``operate supercell`` alias; display repetition stays on the viewer
``supercell`` shorthand and on ``--repeat`` for the terminal loader.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from ..workbench.cli_view import add_view_arguments


def build_operate_parser(subparsers: argparse._SubParsersAction) -> argparse.ArgumentParser:
    parser = subparsers.add_parser(
        "operate",
        help="Commit a structural operation.",
        description=(
            "Run a structural operation on a CIF. "
            "Use build-supercell for a new lattice. "
            "Display repeats are not performed by this command."
        ),
    )
    parser.add_argument(
        "operation",
        help="Operation name, for example build-supercell. 'supercell' is rejected.",
    )
    parser.add_argument("structure", nargs="?", help="Input CIF path.")
    parser.add_argument("--a", type=int)
    parser.add_argument("--b", type=int)
    parser.add_argument("--c", type=int)
    parser.add_argument("--miller", nargs=3, type=int)
    parser.add_argument("--layers", type=int)
    parser.add_argument("--vacuum", type=float)
    parser.add_argument("--params-json", help="JSON object of operation parameters.")
    parser.add_argument("--property-policy", help="JSON object of property policies.")
    parser.add_argument("--request-id")
    disorder = parser.add_argument_group("disorder-candidates")
    disorder.add_argument("--method", choices=("optimal", "enumerate", "random"))
    disorder.add_argument("--count", type=int)
    disorder.add_argument("--seed", type=int)
    disorder.add_argument("--coupled", action="store_true", help="Couple symmetry-related choices.")
    disorder.add_argument("--independent-assemblies", action="store_true",
                          help="Treat distinct named assemblies as independent.")
    disorder.add_argument("--select-realization", metavar="ID",
                          help="Commit this listed scientific realization; omit to list candidates.")
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("-o", "--output", help="Write the committed CIF, or a ZIP with CIF and provenance for disorder-candidates.")
    add_view_arguments(parser)
    parser.add_argument("--json", action="store_true", dest="json_output")
    return parser


def _print_report(args, payload, *, indent=2) -> None:
    from ..workbench.cli_view import brief_fields, select

    if args.select:
        payload = select(json.loads(json.dumps(payload, default=str)), args.select)
    elif args.brief:
        payload, indent = brief_fields(json.loads(json.dumps(payload, default=str))), None
    print(json.dumps(payload, indent=indent, default=str))


def _check_command(operation: str) -> None:
    from difflib import get_close_matches

    from .operations import IMPLEMENTED_COMMANDS

    known = [name.replace("_", "-") for name in IMPLEMENTED_COMMANDS] + ["disorder-candidates"]
    if operation in known:
        return
    near = get_close_matches(operation, known, n=3, cutoff=0.5)
    hint = f"Did you mean {' or '.join(near)}? " if near else ""
    raise ValueError(
        f"unknown structural command {operation!r}. {hint}Commands are {', '.join(known)}."
    )


def operate_main(args: argparse.Namespace) -> None:
    from ..workbench.service import import_file
    from .session import EffectSession

    operation = str(args.operation).strip().lower().replace("_", "-")
    if operation in {"supercell", "operate-supercell"}:
        raise SystemExit("use 'mat-vis operate build-supercell'; 'operate supercell' is not a command")
    if not args.structure:
        raise SystemExit("operate requires a structure file")
    _check_command(operation)
    source_path = Path(args.structure)
    session = EffectSession()
    ref = import_file(session, source_path, input_format="cif")
    if operation == "disorder-candidates":
        _disorder_candidates(args, session, ref)
        return
    if args.coupled or args.independent_assemblies or any(
        value is not None for value in (args.method, args.count, args.seed, args.select_realization)
    ):
        raise ValueError("disorder generation options belong to disorder-candidates")
    from .persistence import export_structure
    command = operation.replace("-", "_")
    params = {}
    if args.params_json:
        params.update(json.loads(args.params_json))
    if args.a is not None or args.b is not None or args.c is not None:
        params.update({"a": args.a, "b": args.b, "c": args.c})
    if args.miller is not None:
        params["miller"] = list(args.miller)
    if args.layers is not None:
        params["layers"] = args.layers
    if args.vacuum is not None:
        params["vacuum"] = args.vacuum
    policy = json.loads(args.property_policy) if args.property_policy else None
    outcome = session.operate(
        command,
        params,
        structure_id=ref.id,
        expected_revision=ref.revision,
        request_id=args.request_id,
        preview=bool(args.preview),
        property_policy=policy,
    )
    payload = outcome.to_dict()
    if payload.get("status") == "committed":
        payload["n_sites"] = session.snapshot(session.current_ref(ref.id)).n_sites
        payload["source_n_sites"] = session.snapshot(ref).n_sites
    if args.output and not args.preview and payload.get("status") == "committed":
        crystal = session.checkout(session.current_ref(ref.id))
        exported = export_structure(session.snapshot(session.current_ref(ref.id)), crystal, fmt="cif")
        Path(args.output).write_text(exported["text"], encoding="utf-8")
        payload["output_path"] = str(args.output)
        payload["export_warnings"] = exported["warnings"]
    if args.json_output or args.brief or args.select:
        _print_report(args, payload)
    else:
        print(
            json.dumps(
                {
                    "command": command,
                    "status": payload.get("status", payload.get("candidate_id")),
                    "output": payload.get("output"),
                },
                default=str,
            )
        )


def _disorder_candidates(args, session, ref):
    """An offline selection names a realization from reproducible generation parameters."""
    from pathlib import Path
    from tempfile import NamedTemporaryFile
    from zipfile import ZIP_DEFLATED, ZipFile

    if args.params_json or args.property_policy or any(
        value is not None for value in (args.a, args.b, args.c, args.miller, args.layers, args.vacuum)
    ):
        raise ValueError("disorder-candidates takes --method, --count, --seed and --select-realization")
    if args.output and (not args.select_realization or Path(args.output).suffix.lower() != ".zip"):
        raise ValueError("to export, pass --select-realization ID and -o result.zip")
    if args.select_realization and args.preview:
        raise ValueError("omit --select-realization to preview the candidate set")
    if args.method == "random" and args.seed is None and args.select_realization:
        raise ValueError("to replay a random realization, pass the seed recorded by the preview")
    result = session.preview_disorder_candidates(
        ref, method=args.method or "enumerate", count=5 if args.count is None else args.count,
        seed=args.seed, coupled=args.coupled, independent_assemblies=args.independent_assemblies,
    )
    if args.select_realization:
        candidate = next((c for c in result["candidates"] if c["realization_id"] == args.select_realization), None)
        if candidate is None:
            raise ValueError("the selected realization is absent from this source and these generation parameters")
        commit = session.commit_candidate(candidate["candidate_id"], expected_revision=ref.revision, request_id=args.request_id)
        result = {**commit.to_dict(), "realization_id": candidate["realization_id"]}
        if args.output:
            export = session.export_scientific_revision(commit.output_ref)
            destination = Path(args.output)
            with NamedTemporaryFile(dir=destination.parent, delete=False) as temporary:
                staging = Path(temporary.name)
            try:
                with ZipFile(staging, "w", compression=ZIP_DEFLATED) as archive:
                    archive.writestr("structure.cif", export["cif"].encode("utf-8"))
                    archive.writestr("provenance.json", json.dumps(export["provenance"], indent=2).encode("utf-8"))
                staging.replace(destination)
            finally:
                staging.unlink(missing_ok=True)
            result["output_path"] = str(destination)
    _print_report(args, result, indent=2 if args.json_output else None)


__all__ = ["build_operate_parser", "operate_main"]
