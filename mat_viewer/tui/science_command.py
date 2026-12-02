"""Run the CLI's scientific capabilities against the terminal's active revision."""

import argparse
import json

from ..workbench.cli import build_parser, execute


def science_command(controller, argv):
    from .operate_command import terminal_source

    parser = argparse.ArgumentParser(add_help=False)
    build_parser(parser.add_subparsers(dest="command"))
    try:
        args = parser.parse_args(["science", *argv])
    except SystemExit as exc:
        raise ValueError("use :science CAPABILITY [--target FILE] [--params-file FILE] [-o RESULT.zip]") from exc
    if args.source:
        raise ValueError("the terminal uses the active scientific revision as its source")
    if args.capability == "list":
        return ", ".join(item["name"] for item in execute(args)["capabilities"] if item["available"])
    from ..workbench.operands import ConstructionRequest, StructureOperand
    from ..workbench.registry import capabilities

    spec = capabilities().get(args.capability)
    session = getattr(controller, "_effect_session", None)
    ref = None
    if spec and spec.operand_model in (StructureOperand, ConstructionRequest) and controller.crystal is not None:
        session, ref = terminal_source(controller.crystal, session, getattr(controller, "_effect_structure_id", None))
    record = execute(args, session=session, ref=ref)
    return json.dumps({"kind": record["kind"], "status": record["status"], "data": record["data"],
                       "warnings": record["warnings"], "output": str(args.output) if args.output else None},
                      ensure_ascii=False)
