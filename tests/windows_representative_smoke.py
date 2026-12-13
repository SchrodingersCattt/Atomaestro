"""Install, CLI, and one CPU render check for the Windows CI job.

The file-lock tests cover sharing modes. This script covers the other
three surfaces that job is expected to exercise: the package imports,
``mat-vis`` answers ``--help``, and a 96 px CPU render of a public CIF
writes a non-empty PNG whose JSON result names the CPU backend.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
CIF = ROOT / "tests" / "fixtures" / "structures" / "synthetic_triclinic.cif"


def _run(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, check=True, capture_output=True, text=True)


def main() -> None:
    import mat_viewer

    if not Path(mat_viewer.__file__).is_file():
        raise SystemExit(f"mat_viewer did not import from a file: {mat_viewer.__file__}")
    help_text = _run([sys.executable, "-m", "mat_viewer.cli", "--help"]).stdout
    if "render" not in help_text:
        raise SystemExit("mat-vis --help did not list render")
    with TemporaryDirectory() as directory:
        output = Path(directory) / "frame.png"
        completed = _run(
            [
                sys.executable,
                "-m",
                "mat_viewer.cli",
                "render",
                str(CIF),
                "-o",
                str(output),
                "--backend",
                "cpu",
                "--view",
                "unit_cell",
                "--no-cell",
                "--width",
                "96",
                "--height",
                "96",
                "--scale",
                "1",
                "--json",
            ]
        )
        payload = json.loads(completed.stdout)
        if payload.get("backend") != "cpu":
            raise SystemExit(payload)
        if not output.is_file() or output.stat().st_size < 32:
            raise SystemExit(f"CPU render did not write a PNG: {output}")
    print("windows representative smoke: import, cli help, cpu png")


if __name__ == "__main__":
    main()
