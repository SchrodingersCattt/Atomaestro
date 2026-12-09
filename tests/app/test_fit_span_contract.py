"""The elongated-frame tolerance accepts the measured WebGL span and rejects a crop."""

from __future__ import annotations

from pathlib import Path

from fit_span_contract import (
    ELONGATED_A_REPEAT,
    ELONGATED_CELL_EXTENT,
    NACL_A_ANGSTROM,
    elongated_span_problem,
    span_slack,
)

ROOT = Path(__file__).resolve().parents[2]
MATRIX = Path(__file__).resolve().parent / "fit_projection_matrix_browser.js"
NACL = ROOT / "tests" / "fixtures" / "structures" / "synthetic_nacl.cif"

# Recorded on main for elongated-1280-perspective. The old cap was 32.
MEASURED_WEBGL_SPAN = 32.256
PLOT_1280 = (1280.0, 800.0)


def test_cell_extent_matches_the_public_nacl_fixture_and_the_browser_repeat():
    line = next(
        item for item in NACL.read_text(encoding="utf-8").splitlines() if "_cell_length_a" in item
    )
    assert float(line.split()[-1]) == NACL_A_ANGSTROM
    source = MATRIX.read_text(encoding="utf-8")
    assert "params: {a: 4, b: 1, c: 1}" in source
    assert ELONGATED_A_REPEAT == 4
    assert ELONGATED_CELL_EXTENT == NACL_A_ANGSTROM * ELONGATED_A_REPEAT


def test_measured_webgl_span_is_inside_the_frame_tolerance():
    width, height = PLOT_1280
    problem = elongated_span_problem(
        MEASURED_WEBGL_SPAN,
        server_span=MEASURED_WEBGL_SPAN,
        plot_width=width,
        plot_height=height,
    )
    assert problem is None
    # A one-pixel drift of that same frame is still the fitted view.
    pixel = MEASURED_WEBGL_SPAN / min(width, height)
    assert span_slack(MEASURED_WEBGL_SPAN, width, height) >= pixel
    near = elongated_span_problem(
        MEASURED_WEBGL_SPAN + pixel,
        server_span=MEASURED_WEBGL_SPAN,
        plot_width=width,
        plot_height=height,
    )
    assert near is None


def test_a_range_that_crops_the_supercell_fails_even_if_paint_matches_the_server():
    cropped = ELONGATED_CELL_EXTENT * 0.5
    problem = elongated_span_problem(
        cropped,
        server_span=cropped,
        plot_width=1280,
        plot_height=800,
    )
    assert problem is not None
    assert "does not contain" in problem


def test_a_painted_span_far_from_the_fit_fails():
    problem = elongated_span_problem(
        MEASURED_WEBGL_SPAN * 2,
        server_span=MEASURED_WEBGL_SPAN,
        plot_width=1280,
        plot_height=800,
    )
    assert problem is not None
    assert "frame tolerance" in problem


def test_slack_grows_when_the_short_side_shrinks():
    phone = span_slack(MEASURED_WEBGL_SPAN, 360, 120)
    desktop = span_slack(MEASURED_WEBGL_SPAN, 1280, 800)
    assert phone > desktop > 0
