"""Stage-isolated cold/warm benchmarks over the versioned benchmark corpus.

Each cold sample runs in a fresh interpreter: prerequisites are built
untimed, then the stage is timed once (cold) and ``warm`` more times in the
same process. Peak RSS is therefore per fixture and stage, and covers the
interpreter, imports and prerequisites as well as the stage itself.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .bench_pipeline import _git_revision, _package_provenance, _peak_rss_mib
from .manifest import fixture_paths, load_manifest

SCHEMA = "mattervis.perf.stages/v1"
ROOT = Path(__file__).resolve().parents[2]
DISPLAY_MODE = "unit_cell"

# A prepared stage: the timed call, and a description of its last result.
Prepared = tuple[Callable[[], Any], Callable[[Any], dict[str, Any]]]


def _load(path: str):
    from mat_viewer.loader import build_loaded_crystal

    name = Path(path).stem
    return build_loaded_crystal(name=name, cif_path=path, title=name, source="upload")


def _scene(bundle):
    from mat_viewer.loader import build_bundle_scene

    return build_bundle_scene(bundle, display_mode=DISPLAY_MODE, show_hydrogen=True, preset={})


def _scene_counts(scene: dict[str, Any]) -> dict[str, Any]:
    return {"atoms": len(scene["draw_atoms"]), "bonds": len(scene["bonds"])}


def _prepare_parse(path: str, _output: Path) -> Prepared:
    from mat_viewer.structure.cif_parse import load_cif

    return lambda: load_cif(path), lambda parsed: {"atoms": len(parsed.atoms)}


def _prepare_load(path: str, _output: Path) -> Prepared:
    return lambda: _load(path), lambda bundle: {"atoms": len(bundle.raw_atoms)}


def _prepare_bonds(path: str, _output: Path) -> Prepared:
    from mat_viewer.loader.disorder import load_crystal_disorder
    from mat_viewer.structure.cif_parse import load_cif
    from mat_viewer.structure.molcrys_bridge import analyze

    parsed = load_cif(path)
    atoms, _resolution = load_crystal_disorder(parsed.atoms, parsed.crystal)
    return (
        lambda: analyze(atoms, parsed.matrix),
        lambda result: {"atoms": len(atoms), "bonds": len(result.bond_pairs)},
    )


def _prepare_scene(path: str, _output: Path) -> Prepared:
    bundle = _load(path)
    # Loading may already have cached a scene; the first timed call must not.
    bundle.scene_cache.clear()
    return lambda: _scene(bundle), _scene_counts


def _prepare_figure(path: str, _output: Path) -> Prepared:
    from mat_viewer.renderer import build_figure, style_from_controls

    scene = _scene(_load(path))
    style = dict(scene.get("style") or {})
    style.update(style_from_controls(1.0, 0.12, 0.35, 0.12, []))
    scene.pop("_mesh_trace_cache", None)
    return (
        lambda: build_figure(scene, style),
        lambda figure: {
            **_scene_counts(scene),
            "traces": len(figure.data),
            "output_bytes": len(figure.to_json().encode("utf-8")),
        },
    )


def _prepare_plan(path: str, _output: Path) -> Prepared:
    from mat_viewer.render.planning import prepare_render

    scene = _scene(_load(path))
    return (
        lambda: prepare_render(scene),
        lambda plan: {**_scene_counts(scene), "primitives": len(plan.primitives)},
    )


def _prepare_export(extension: str) -> Callable[[str, Path], Prepared]:
    def prepare(path: str, output: Path) -> Prepared:
        from mat_viewer.render.cpu import render
        from mat_viewer.render.planning import prepare_render

        scene = _scene(_load(path))
        plan = prepare_render(scene)
        destination = output / f"export.{extension}"
        return (
            lambda: render(plan, destination),
            lambda _result: {
                **_scene_counts(scene),
                "primitives": len(plan.primitives),
                "output_bytes": destination.stat().st_size,
            },
        )

    return prepare


STAGES: dict[str, Callable[[str, Path], Prepared]] = {
    "parse": _prepare_parse,
    "load": _prepare_load,
    "bonds": _prepare_bonds,
    "scene": _prepare_scene,
    "figure": _prepare_figure,
    "plan": _prepare_plan,
    "export_png": _prepare_export("png"),
    "export_svg": _prepare_export("svg"),
    "export_pdf": _prepare_export("pdf"),
}


def _process_peak_rss_mib() -> float | None:
    # Linux ru_maxrss survives exec and can report the parent's peak.
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmHWM:"):
                return float(line.split()[1]) / 1024.0
    except OSError:
        pass
    return _peak_rss_mib()


def _timed(call: Callable[[], Any]) -> tuple[float, Any]:
    started = time.perf_counter()
    result = call()
    return (time.perf_counter() - started) * 1000.0, result


def measure_here(stage: str, path: str, *, warm: int) -> dict[str, Any]:
    """Time one stage in this process (one cold call, then ``warm`` calls)."""
    with tempfile.TemporaryDirectory(prefix="mattervis-bench-") as temp_dir:
        call, describe = STAGES[stage](path, Path(temp_dir))
        cold_ms, result = _timed(call)
        warm_ms = []
        for _ in range(warm):
            elapsed, result = _timed(call)
            warm_ms.append(elapsed)
        peak = _process_peak_rss_mib()
        return {"cold_ms": cold_ms, "warm_ms": warm_ms, "peak_rss_mib": peak, "counts": describe(result)}


def _run_child(stage: str, path: str, *, warm: int, timeout: float) -> dict[str, Any]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(ROOT), env.get("PYTHONPATH")]))
    with tempfile.TemporaryDirectory(prefix="mattervis-bench-") as temp_dir:
        result_path = Path(temp_dir) / "result.json"
        command = [
            sys.executable, "-m", "mat_viewer.perf.stages",
            "--child", stage, path, str(result_path), "--warm", str(warm),
        ]
        try:
            done = subprocess.run(command, check=False, env=env, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"timed out after {timeout:g} s") from None
        if done.returncode != 0:
            tail = done.stderr.strip().splitlines()[-1:] or [f"exit code {done.returncode}"]
            raise RuntimeError(tail[0])
        return json.loads(result_path.read_text(encoding="utf-8"))


def _summary(samples: list[float]) -> dict[str, Any] | None:
    if not samples:
        return None
    return {
        "n": len(samples),
        "median_ms": statistics.median(samples),
        "mean_ms": statistics.mean(samples),
        "min_ms": min(samples),
        "max_ms": max(samples),
        "stdev_ms": statistics.stdev(samples) if len(samples) > 1 else 0.0,
        "samples_ms": samples,
    }


def _cpu_model() -> str:
    try:
        if sys.platform == "darwin":
            return subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"], text=True).strip()
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except (OSError, subprocess.CalledProcessError):
        pass
    return platform.processor()


def _environment() -> dict[str, Any]:
    try:
        memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024.0**2
    except (AttributeError, OSError, ValueError):
        memory = None
    try:
        dirty = bool(
            subprocess.check_output(
                ["git", "-C", str(ROOT), "status", "--porcelain"], stderr=subprocess.DEVNULL, text=True
            ).strip()
        )
    except (OSError, subprocess.CalledProcessError):
        dirty = None
    packages = ("atomaestro", "molcrys-kit", "numpy", "numba", "plotly", "matplotlib", "pillow")
    return {
        "revision": _git_revision(ROOT),
        "dirty": dirty,
        "python": sys.version,
        "platform": platform.platform(),
        "cpu": _cpu_model(),
        "cpu_count": os.cpu_count(),
        "memory_mib": memory,
        "packages": {name: _package_provenance(name)["version"] for name in packages},
        "thread_env": {
            name: os.environ.get(name)
            for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMBA_NUM_THREADS")
        },
    }


def run_stages(
    *,
    manifest_path: str | Path | None = None,
    fixture_ids: list[str] | None = None,
    stages: list[str] | None = None,
    cold: int = 3,
    warm: int = 3,
    timeout: float = 900.0,
) -> dict[str, Any]:
    """Run the selected stages and return a JSON-safe report."""
    if cold < 1 or warm < 0:
        raise ValueError("cold must be >= 1 and warm >= 0")
    selected = list(dict.fromkeys(stages or STAGES))
    unknown = sorted(set(selected) - set(STAGES))
    if unknown:
        raise ValueError(f"unknown stage(s) {unknown}; choose from {list(STAGES)}")
    manifest = load_manifest(manifest_path)
    entries = fixture_paths(manifest)
    if fixture_ids:
        missing = sorted(set(fixture_ids) - {entry["id"] for entry in entries})
        if missing:
            raise ValueError(f"unknown fixture id(s): {missing}")
        entries = [entry for entry in entries if entry["id"] in fixture_ids]

    results = []
    for entry in entries:
        for stage in selected:
            print(f"{entry['id']}: {stage}", file=sys.stderr, flush=True)
            record: dict[str, Any] = {"fixture": entry["id"], "stage": stage}
            try:
                samples = [
                    _run_child(stage, entry["path"], warm=warm, timeout=timeout) for _ in range(cold)
                ]
            except Exception as exc:  # noqa: BLE001 - record the failure, keep measuring
                record.update(status="error", error=str(exc))
            else:
                peaks = [s["peak_rss_mib"] for s in samples if s["peak_rss_mib"] is not None]
                record.update(
                    status="ok",
                    cold=_summary([s["cold_ms"] for s in samples]),
                    warm=_summary([value for s in samples for value in s["warm_ms"]]),
                    peak_rss_mib=max(peaks) if peaks else None,
                    counts=samples[-1]["counts"],
                )
            results.append(record)

    return {
        "schema": SCHEMA,
        "environment": _environment(),
        "options": {"stages": selected, "cold": cold, "warm": warm, "display_mode": DISPLAY_MODE},
        "fixtures": [
            {key: entry[key] for key in ("id", "category", "size_class", "source", "license", "sha256") if key in entry}
            for entry in entries
        ],
        "results": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stage-level cold/warm benchmarks (no browser stages).")
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument("--fixture", action="append", dest="fixtures", help="Manifest id; repeatable.")
    parser.add_argument("--stage", action="append", dest="stages", choices=list(STAGES), help="Repeatable.")
    parser.add_argument("--cold", type=int, default=3, help="Fresh-process samples per stage.")
    parser.add_argument("--warm", type=int, default=3, help="Extra in-process repeats per cold sample.")
    parser.add_argument("--timeout", type=float, default=900.0, help="Seconds per fresh process.")
    parser.add_argument("--smoke", action="store_true", help="First fixture, one cold and one warm sample.")
    parser.add_argument("--output", type=Path, default=None, help="JSON output path (default: stdout).")
    parser.add_argument("--child", nargs=3, metavar=("STAGE", "PATH", "RESULT"), help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if args.child:
        stage, path, result_path = args.child
        Path(result_path).write_text(json.dumps(measure_here(stage, path, warm=args.warm)), encoding="utf-8")
        return 0

    fixtures, cold, warm = args.fixtures, args.cold, args.warm
    if args.smoke:
        fixtures = fixtures or [load_manifest(args.manifest)["entries"][0]["id"]]
        cold, warm = 1, 1
    report = run_stages(
        manifest_path=args.manifest,
        fixture_ids=fixtures,
        stages=args.stages,
        cold=cold,
        warm=warm,
        timeout=args.timeout,
    )
    encoded = json.dumps(report, indent=2, sort_keys=True)
    if args.output:
        args.output.write_text(encoded + "\n", encoding="utf-8")
    else:
        print(encoded)
    return 1 if any(row["status"] != "ok" for row in report["results"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
