"""Known gaps between the backends and the physical-scale contract.

This is the only place the conformance suite may expect a failure. Each
entry turns its combinations into ``xfail(strict=True)``: while the
backend is wrong the test xfails; once it is fixed the test XPASSes,
strict mode turns that into a failure, and the entry must be deleted.
``test_ledger.py`` rejects entries that name an unknown backend, check or
case, and entries that no generated test uses.

``check="*"`` covers every check of the backend (used for "no adapter
yet"). ``cases=None`` covers every case the backend runs.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

ANY_CHECK = "*"
EXPECTED_FAILURES = (AssertionError, pytest.fail.Exception)
NO_ADAPTER = "no adapter yet"


@dataclass(frozen=True)
class LedgerEntry:
    backend: str
    check: str
    reason: str
    cases: frozenset[str] | None = None

    def covers(self, backend: str, case_id: str, check: str) -> bool:
        return (
            self.backend == backend
            and self.check in (ANY_CHECK, check)
            and (self.cases is None or case_id in self.cases)
        )


def _cases(*names: str) -> frozenset[str]:
    return frozenset(names)


_ZOOMED = _cases("zoom_in_80", "zoom_out_20", "extreme_4", "extreme_400")

FLAT_MARKERS = (
    "flat material draws atoms as Plotly Scatter3d markers sized by "
    "flat_visual_pixel_scale (30 px/A x scatter_atom_scale): a fixed screen size "
    "that zoom does not change (traces_atoms._flat_atom_marker_size)"
)
FAST_MARKERS = (
    "fast_rendering draws atoms as Scatter3d markers and bonds as Scatter3d lines "
    "sized once from the fitted viewport (flat_projected_pixel_scale, 1.5 px bond "
    "floor); client-side zoom does not resize them"
)
TERMINAL_GLYPH = "terminal atoms are single glyphs, one cell wide at every scale"
WEBGL_RADII = (
    "the viewer model has no radius field: crystal_gl.js hard-codes radii "
    "(H 0.21, Cl 0.47, others 0.36 A; bonds 0.087 A), so 0.4/0.1 A cannot be requested"
)
LINKED_PANELS = (
    "uniform_camera shares ortho_scale (world half-height), not px/A: linked "
    "panels of different pixel height show different scales"
)

LEDGER: tuple[LedgerEntry, ...] = (
    # Legacy Dash/Plotly trace path.
    LedgerEntry("plotly_legacy_flat", "atom_diameter", FLAT_MARKERS),
    LedgerEntry("plotly_legacy_flat", "zoom_ratio", FLAT_MARKERS, _ZOOMED),
    LedgerEntry("plotly_legacy_fast", "atom_diameter", FAST_MARKERS),
    LedgerEntry("plotly_legacy_fast", "bond_width", FAST_MARKERS),
    LedgerEntry("plotly_legacy_fast", "zoom_ratio", FAST_MARKERS, _ZOOMED),
    # Terminal viewer.
    LedgerEntry(
        "terminal", "atom_diameter", TERMINAL_GLYPH,
        _cases("base_40", "zoom_in_80", "reset_40", "rotated_40"),
    ),
    LedgerEntry(
        "terminal", ANY_CHECK,
        "at 0.5 columns/A the two atoms fall in neighbouring cells and one glyph "
        "overwrites the other; the pair is not drawn",
        _cases("extreme_4"),
    ),
    LedgerEntry(
        "terminal", ANY_CHECK,
        "columns_per_angstrom is limited to 0.25..32 and 50 columns/A is rejected "
        "with an error: a reported limit, as the contract allows, but not the scale",
        _cases("extreme_400"),
    ),
    # Standalone/embedded WebGL viewer.
    LedgerEntry("webgl", "atom_diameter", WEBGL_RADII),
    LedgerEntry("webgl", "bond_width", WEBGL_RADII),
    # Linked panels through the public RenderPlan API.
    LedgerEntry("cpu_raster", "cross_panel", LINKED_PANELS,
                _cases("linked_different_size", "linked_zoom_different_size")),
    LedgerEntry("matplotlib", "cross_panel", LINKED_PANELS,
                _cases("linked_different_size", "linked_zoom_different_size")),
    # Backends without an adapter in this suite.
    LedgerEntry("cpu_vector_pdf", ANY_CHECK,
                f"{NO_ADAPTER}: PDF content streams are compressed; the SVG adapter covers the same vector_scene"),
    LedgerEntry("flat_ortep", ANY_CHECK,
                f"{NO_ADAPTER}: ADP ellipse sizes need an ORTEP oracle; bond width is max(1.0, 12*bond_radius) pt at every scale"),
    LedgerEntry("ortep_orbit", ANY_CHECK,
                f"{NO_ADAPTER}: browser-only Dash asset; line widths use max(1, ...) px floors"),
    LedgerEntry("preview", ANY_CHECK,
                f"{NO_ADAPTER}: the preview cache routes plans to the CPU/GPU backends measured here"),
    LedgerEntry("interactive_html", ANY_CHECK,
                f"{NO_ADAPTER}: needs a plotly.js framebuffer measurement in a browser; trace geometry is covered by the plotly_legacy_* rows"),
    LedgerEntry("vtk_cube", ANY_CHECK,
                f"{NO_ADAPTER}: experimental PyVista figure without a RenderPlan or OSMesa on every runner"),
)


def entry_for(backend: str, case_id: str, check: str) -> LedgerEntry | None:
    matches = [entry for entry in LEDGER if entry.covers(backend, case_id, check)]
    if len(matches) > 1:
        raise AssertionError(f"overlapping ledger entries for {backend}/{case_id}/{check}")
    return matches[0] if matches else None


def marks_for(backend: str, case_id: str, check: str) -> list:
    entry = entry_for(backend, case_id, check)
    if entry is None:
        return []
    # ``raises`` keeps the ledger honest: only a failed check (an assertion
    # or the suite's explicit pytest.fail) counts as the expected failure. A
    # harness error such as a TypeError still fails the test.
    return [pytest.mark.xfail(strict=True, raises=EXPECTED_FAILURES, reason=f"ledger: {entry.reason}")]
