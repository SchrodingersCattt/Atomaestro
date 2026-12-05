"""Measure scientific report replay, cell scaling and individual path-frame inspection."""

from __future__ import annotations

import argparse
import gc
import hashlib
from importlib.metadata import version
from importlib.util import find_spec
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
import tracemalloc
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


def measured(operation):
    """Measure one caller operation. Peak bytes cover allocations traced by Python."""
    gc.collect()
    tracemalloc.start()
    try:
        start = perf_counter()
        result = operation()
        seconds = perf_counter() - start
        _, peak = tracemalloc.get_traced_memory()
        return result, {"wall_seconds": seconds, "peak_traced_bytes": peak}
    finally:
        tracemalloc.stop()


def available(name, registry):
    if name not in registry:
        return "capability is unregistered"
    missing = registry[name].missing()
    return f"missing {', '.join(missing)}" if missing else None


def report_case(board, ref, name):
    def run():
        return board.run(name, ref)

    cold, first = measured(run)
    identifier = cold["artifact_id"]
    output = board.artifacts.path(identifier)
    before = output.stat()
    warm, second = measured(run)
    after = output.stat()
    return {
        "status": cold["status"], "parameters": cold["parameters"],
        "artifact_id": identifier, "archive_bytes": after.st_size,
        "first_run": first, "second_run": second,
        "same_result": identifier == warm["artifact_id"],
        "reused_archive": (os.path.samestat(before, after)
                           and before.st_mtime_ns == after.st_mtime_ns),
    }


def measure_cells(root, source, scales, registry):
    from mat_viewer.effects.session import EffectSession
    from mat_viewer.workbench.service import ScientificWorkbench, import_file

    cases = []
    for scale in scales:
        session = EffectSession()
        board = ScientificWorkbench(session, root / f"cell-{scale}")
        parent, load = measured(lambda: import_file(session, source))
        ref = parent
        case = {"repeat": [scale] * 3, "load": load, "reports": {}}
        if scale > 1:
            built, case["build_supercell"] = measured(lambda: session.operate(
                "build_supercell", {key: scale for key in "abc"},
                structure_id=parent.id, expected_revision=parent.revision,
            ))
            ref = built.output_ref
        snapshot = session.snapshot(ref)
        case.update(n_sites=snapshot.n_sites, input_fingerprint=snapshot.fingerprint)
        for name in ("composition", "validate", "interactions"):
            reason = available(name, registry)
            case["reports"][name] = ({"status": "unavailable", "reason": reason}
                                     if reason else report_case(board, ref, name))
        cases.append(case)
    return cases


def measure_paths(root, endpoints, frame_counts, registry):
    from mat_viewer.effects.session import EffectSession
    from mat_viewer.workbench.service import ScientificWorkbench, import_file

    reason = available("interpolate_crystal", registry)
    if reason:
        return [{"status": "unavailable", "reason": reason}]
    session = EffectSession()
    board = ScientificWorkbench(session, root / "paths")
    source, target = (import_file(session, path, structure_id=name)
                      for name, path in zip(("start", "end"), endpoints))
    has_views = find_spec("mat_viewer.workbench.artifact_projection") is not None
    cases = []
    for count in frame_counts:
        result, generation = measured(lambda: board.run(
            "interpolate_crystal", source, {"n_images": count}, target_ref=target,
        ))
        case = {"frame_count": count, "generation": generation,
                "status": result["status"], "artifact_id": result["artifact_id"]}
        cases.append(case)
        if result["status"] != "constructed":
            case["warnings"] = result["warnings"]
            continue
        frames = result["data"]["frames"]
        index = len(frames) // 2
        member = frames[index].get("native_member", frames[index]["member"])
        case.update(frame_index=index, frame_member=member,
                    archive_bytes=board.artifacts.path(result["artifact_id"]).stat().st_size)
        _, case["read_one_frame"] = measured(lambda: board.artifacts.member(result, member))
        if not has_views:
            case["preview"] = {"status": "unavailable", "reason": "scientific view adapter is uninstalled"}
            continue
        from mat_viewer.workbench.artifact_projection import artifact_views

        with patch.object(board.artifacts, "member", wraps=board.artifacts.member) as reads:
            view, case["preview"] = measured(lambda: artifact_views(
                board, result["artifact_id"], index=index, cancel=lambda: False,
            ))
        fetched = [call.args[1] for call in reads.call_args_list]
        frame_members = {row[key] for row in frames for key in ("member", "native_member") if key in row}
        if result["data"]["trajectory"] in fetched or [name for name in fetched if name in frame_members] != [member]:
            raise ValueError(f"preview fetched unexpected path members: {fetched}")
        case["preview"].update(members_read=fetched, png_sha256=view["panels"][0]["png_sha256"])
    return cases


def source_record(path):
    return {"name": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "bytes": path.stat().st_size}


def code_revision(package_root):
    result = subprocess.run(["git", "rev-parse", "HEAD"], cwd=package_root,
                            capture_output=True, text=True, check=False)
    return result.stdout.strip() if result.returncode == 0 else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT / "benchmarks/structures/low_symmetry.cif")
    parser.add_argument("--scales", type=int, nargs="+", default=[1, 2],
                        help="Isotropic unit-cell multipliers.")
    parser.add_argument("--path", type=Path, nargs=2, metavar=("START", "END"))
    parser.add_argument("--frame-counts", type=int, nargs="+", default=[9, 65])
    parser.add_argument("-o", "--output", type=Path, help="Write the JSON observation to this file.")
    args = parser.parse_args()
    if min(args.scales) < 1 or min(args.frame_counts) < 2:
        parser.error("scales must be positive and path frame counts must be at least two")
    import mat_viewer
    from mat_viewer.workbench.registry import capabilities

    registry = capabilities()
    package_root = Path(mat_viewer.__file__).resolve().parents[1]
    with TemporaryDirectory(prefix="atomaestro-benchmark-") as directory:
        root = Path(directory)
        result = {
            "schema": "atomaestro.scientific-performance/v1", "python": platform.python_version(),
            "platform": platform.platform(), "molcryskit": version("molcrys-kit"),
            "git_commit": code_revision(package_root), "source": source_record(args.source),
            "threads": {key: os.environ.get(key) for key in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS")},
            "cells": measure_cells(root, args.source, args.scales, registry),
        }
        if args.path:
            result["endpoints"] = [source_record(path) for path in args.path]
            result["paths"] = measure_paths(root, args.path, args.frame_counts, registry)
    report = json.dumps(result, indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report, encoding="utf-8")
    else:
        print(report, end="")


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    main()
