"""Generate inspectable terminal-controller verification frames.

Run with ``python scripts/10_tui_controller_visuals.py``. Frames are written
to a temporary directory outside the repository. Pass ``--output`` to choose
another path. ``verification_screens/`` is gitignored and is not part of the
tree; do not commit these captures.
"""

from __future__ import annotations

import argparse
import tempfile
from pathlib import Path

from mat_viewer.tui import TerminalViewController


ROOT = Path(__file__).resolve().parents[1]


def default_output() -> Path:
    """Temporary review directory, outside the repository."""
    return Path(tempfile.gettempdir()) / "atomaestro-verification-screens" / "tui_controller"


def _write(output: Path, name: str, controller: TerminalViewController) -> None:
    observation = controller.observe()
    (output / f"{name}.txt").write_text(
        f"{observation.title}\n\n{observation.frame}\n",
        encoding="utf-8",
    )


def main(output: Path | None = None) -> Path:
    destination = (output or default_output()).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    dap4 = ROOT / "scripts" / "data" / "DAP-4.cif"

    mono = TerminalViewController.from_file(str(dap4), width=80, height=22, mono=True)
    _write(destination, "01_initial_mono", mono)
    mono.orbit(yaw_deg=45.0, pitch_deg=20.0)
    _write(destination, "02_orbit_mono", mono)
    mono.focus_molecule({"display_molecule_index": 0})
    _write(destination, "03_focus_mono", mono)
    mono.set_display(display_level="molecule", show_minor=True)
    _write(destination, "04_molecule_minor_mono", mono)

    color = TerminalViewController.from_file(str(dap4), width=80, height=22, mono=False)
    color.orbit(yaw_deg=45.0, pitch_deg=20.0)
    color.set_display(display_level="molecule", show_minor=True)
    _write(destination, "05_molecule_minor_color", color)

    selected = TerminalViewController.from_file(
        str(dap4), width=80, height=22, mono=True, label_mode="label"
    )
    selected.select_atom(
        {"display_copy_id": selected.crystal.atoms[0].display_copy_id}
    )
    _write(destination, "06_selected_atom_mono", selected)
    print(destination)
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=None)
    main(parser.parse_args().output)
