"""Run the CLI's scientific capabilities against the terminal's active revision."""

import argparse
import json

from ..workbench.cli import build_parser, execute


def science_command(controller, argv):
    from ..effects.session import EffectSession
    from ..workbench.service import import_file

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
    crystal = controller.crystal
    session = getattr(controller, "_effect_session", None) or EffectSession()
    structure_id = getattr(controller, "_effect_structure_id", None) or crystal.title or "structure"
    frame = str(getattr(crystal, "frame_index", 0))
    if session.has(structure_id, frame):
        ref = session.current_ref(structure_id, frame)
    else:
        if not crystal.source_path:
            raise ValueError("the active terminal structure has no scientific source")
        ref = import_file(session, crystal.source_path, structure_id=structure_id, frame_index=int(frame))
    record = execute(args, session=session, ref=ref)
    return json.dumps({"kind": record["kind"], "status": record["status"], "data": record["data"],
                       "warnings": record["warnings"], "output": str(args.output) if args.output else None},
                      ensure_ascii=False)
