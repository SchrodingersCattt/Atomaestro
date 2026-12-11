"""Painted WebGL span limits for the elongated NaCl supercell.

A painted x span has to satisfy the fixed exclusive cap
``ELONGATED_SPAN_MIN_ANGSTROM < span < ELONGATED_SPAN_MAX_ANGSTROM``
before the Fit box is computed. 32.256 Å was a race: the cell-box
checkbox applied to the previous scene. Matching the server Fit box
does not make that span legal.

Spans that pass the cap still have to land on the x width of the Fit
data box for the public 4×1×1 supercell, on both the painted side and
the server side. The slack is the frame tolerance (1.5 px on the short
side, or one eighth of the fit margin). A range that cannot hold the
cell still fails on its own.

The reference Fit box is measured in-process, and that measurement can
lose the cell box the same way the browser did. So it is not trusted on
its own: the server state must hold ``unit_cell_box`` when Fit runs, and
the measured span must sit within the frame tolerance of the boxed Fit
span, about 29.10 Å. Without the box the same Fit measures about
32.2 Å, which is the number the race painted.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from mat_viewer.render.screen_projection import FIT_MARGIN_FRACTION

# ``tests/fixtures/structures/synthetic_nacl.cif`` ``_cell_length_a``.
# The matrix runner grows that cell with ``build_supercell`` a=4, b=1, c=1.
NACL_A_ANGSTROM = 5.64
ELONGATED_A_REPEAT = 4
ELONGATED_CELL_EXTENT = NACL_A_ANGSTROM * ELONGATED_A_REPEAT
# Exclusive on both ends, matching the historical browser assertion.
# 32.256 Å was a race: the cell-box checkbox applied to the previous
# scene. Matching the server Fit box does not make it legal.
ELONGATED_SPAN_MIN_ANGSTROM = 18.0
ELONGATED_SPAN_MAX_ANGSTROM = 32.0
# X width of the Fit data box for the 4×1×1 supercell with the unit-cell
# box on, at the reference 1280×800 perspective plot. Measured 29.0976 Å
# at be1fe9a5. The same Fit without the box measures about 32.2 Å.
ELONGATED_BOXED_FIT_SPAN_ANGSTROM = 29.10
REFERENCE_PLOT = (1280, 800)
_FIT_PIXEL_SLACK = 1.5
# One eighth of the 8% fit pad. The painted shutter already uses this
# fraction when it decides the WebGL ranges match the fitted ranges.
_SHUTTER_RELATIVE = FIT_MARGIN_FRACTION / 8.0
_NACL_CIF = Path(__file__).resolve().parent / "fixtures" / "structures" / "synthetic_nacl.cif"
_EXPECTED_ELONGATED_SPAN: float | None = None


def span_slack(reference_span: float, plot_width: float, plot_height: float) -> float:
    """Data-unit tolerance for one fitted axis on this canvas.

    ``1.5`` px is the CPU fit's projection slack, converted with this
    plot's short side so a smaller frame gets a larger data allowance.
    The other term is one eighth of the fit margin, as a fraction of
    the reference span. The larger of the two is the tolerance. The
    reference is the fitted box, so a wrong server span cannot widen it.
    """

    short = max(min(float(plot_width), float(plot_height)), 1.0)
    pixel = float(reference_span) / short
    return max(_FIT_PIXEL_SLACK * pixel, _SHUTTER_RELATIVE * float(reference_span))


def expected_elongated_span() -> float:
    """X width of the Fit data box for the public 4×1×1 NaCl supercell.

    This is the range the Fit action stores, not a span passed in by the
    test that is being judged. Callers that agree with each other but
    not with this box are a crop or a blown-up frame.

    The value is cached only after ``reference_fit_problem`` accepts the
    measurement, so a reference that lost the cell box raises here
    instead of becoming the yardstick.
    """

    global _EXPECTED_ELONGATED_SPAN
    if _EXPECTED_ELONGATED_SPAN is None:
        record = measure_elongated_fit()
        problem = reference_fit_problem(record)
        if problem is not None:
            raise RuntimeError(problem)
        _EXPECTED_ELONGATED_SPAN = float(record["span"])
    return _EXPECTED_ELONGATED_SPAN


def reference_fit_problem(record: dict) -> str | None:
    """Return why a reference Fit measurement is not the boxed Fit, or None.

    ``display_options`` and ``display_mode`` are the server state read
    right before Fit ran. The span has to be within the frame tolerance
    of ``ELONGATED_BOXED_FIT_SPAN_ANGSTROM`` at ``REFERENCE_PLOT``.
    """

    options = list(record.get("display_options") or [])
    if "unit_cell_box" not in options:
        return f"reference Fit ran without unit_cell_box in display_options {options}"
    mode = record.get("display_mode")
    if mode != "unit_cell":
        return f"reference Fit ran in display_mode {mode!r}, not 'unit_cell'"
    span = float(record["span"])
    anchor = ELONGATED_BOXED_FIT_SPAN_ANGSTROM
    slack = span_slack(anchor, *REFERENCE_PLOT)
    delta = abs(span - anchor)
    if delta > slack:
        diagnostics = {
            key: record.get(key)
            for key in ("show_unit_cell", "default_eye", "spans", "aspect_scale")
            if key in record
        }
        return (
            f"reference Fit span {span:.6g} Å is {delta:.6g} Å from the boxed Fit span "
            f"{anchor:g} Å, past the {slack:.6g} frame tolerance; about 32.2 Å is the "
            f"Fit without the cell box; Fit inputs {diagnostics}"
        )
    return None


def measure_elongated_fit() -> dict:
    """Run Fit once on a fresh backend and return what it framed.

    Uncached. The returned ``display_options`` and ``display_mode`` are
    read from the server state immediately before the Fit call.
    """

    from mat_viewer.app import ViewerBackend

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        local = root / ".local"
        local.mkdir()
        (local / "catalog.local.json").write_text(
            json.dumps(
                {
                    "structures": {
                        "nacl": {
                            "cif_path": str(_NACL_CIF.resolve()),
                            "title": "nacl",
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        backend = ViewerBackend(
            preset_path=str(root / "preset.json"),
            root_dir=str(root),
            names=["nacl"],
        )
        try:
            scene_id = backend.active_scene_id()
            grown = backend.operate(
                "build_supercell",
                {"a": ELONGATED_A_REPEAT, "b": 1, "c": 1},
                scene_id=scene_id,
                expected_revision=1,
            )
            elongated = grown["scene_id"]
            state = backend.get_state(elongated)
            options = [
                item
                for item in (state.get("display_options") or [])
                if item != "unit_cell_box"
            ]
            options.append("unit_cell_box")
            backend.patch_state(
                {
                    "display_mode": "unit_cell",
                    "display_options": options,
                    "projection": "perspective",
                },
                scene_id=elongated,
                broadcast=False,
            )
            # Copy what the server holds at the Fit call. That is the
            # state Fit frames, so it is the state the record reports.
            before_fit = backend.get_state(elongated)
            at_fit = {
                "display_options": list(before_fit.get("display_options") or []),
                "display_mode": before_fit.get("display_mode"),
                "projection": before_fit.get("projection"),
            }
            # Diagnostics only: which Fit branch ran and from which pose.
            # The no-box branch rebuilds all three ranges from the atoms;
            # the boxed branch widens all three by one factor when the
            # projected box leaves the 0.92 window for the default eye.
            fit_style = backend.style_for_state(before_fit)
            at_fit["show_unit_cell"] = bool(fit_style.get("show_unit_cell"))
            at_fit["default_eye"] = backend.default_camera(before_fit).get("eye")
            width, height = REFERENCE_PLOT
            backend.camera_action(
                "fit",
                scene_id=elongated,
                broadcast=False,
                width=width,
                height=height,
            )
            after_fit = backend.get_state(elongated)
            fitted = after_fit["fit_axis_ranges"]
            ranges = fitted["x"]
            span = float(ranges[1]) - float(ranges[0])
            at_fit["spans"] = {
                axis: round(float(fitted[axis][1]) - float(fitted[axis][0]), 4)
                for axis in ("x", "y", "z")
            }
            at_fit["aspect_scale"] = after_fit.get("camera_aspect_scale")
        finally:
            backend.close(wait=False)
    return {"span": span, **at_fit}


def elongated_span_problem(
    span: float,
    *,
    server_span: float,
    plot_width: float,
    plot_height: float,
    cell_extent: float = ELONGATED_CELL_EXTENT,
) -> str | None:
    """Return why this painted span is not the fitted frame, or None.

    The cap is decided before the Fit box is loaded, so a raced box
    cannot authorize a span outside it.
    """

    if not ELONGATED_SPAN_MIN_ANGSTROM < span < ELONGATED_SPAN_MAX_ANGSTROM:
        return (
            f"painted span {span:.6g} Å fails the fixed "
            f"{ELONGATED_SPAN_MAX_ANGSTROM:g} Å cap "
            f"({ELONGATED_SPAN_MIN_ANGSTROM:g} < span < "
            f"{ELONGATED_SPAN_MAX_ANGSTROM:g})"
        )
    if span <= cell_extent:
        return (
            f"x span {span:.6g} does not contain the {cell_extent:.6g} Å supercell"
        )
    expected = expected_elongated_span()
    slack = span_slack(expected, plot_width, plot_height)
    paint_delta = abs(float(span) - expected)
    if paint_delta > slack:
        return (
            f"painted span {span:.6g} differs from fitted span {expected:.6g} "
            f"by {paint_delta:.6g}, past the {slack:.6g} frame tolerance"
        )
    server_delta = abs(float(server_span) - expected)
    if server_delta > slack:
        return (
            f"server span {server_span:.6g} differs from fitted span {expected:.6g} "
            f"by {server_delta:.6g}, past the {slack:.6g} frame tolerance"
        )
    pair_delta = abs(float(span) - float(server_span))
    if pair_delta > slack:
        return (
            f"painted span {span:.6g} differs from server span {server_span:.6g} "
            f"by {pair_delta:.6g}, past the {slack:.6g} frame tolerance"
        )
    return None
