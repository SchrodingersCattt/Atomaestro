"""The elongated-frame tolerance accepts the Fit box and rejects a crop."""

from __future__ import annotations

from pathlib import Path

from fit_span_contract import (
    ELONGATED_A_REPEAT,
    ELONGATED_CELL_EXTENT,
    NACL_A_ANGSTROM,
    elongated_span_problem,
    expected_elongated_span,
    span_slack,
)

ROOT = Path(__file__).resolve().parents[2]
MATRIX = Path(__file__).resolve().parent / "fit_projection_matrix_browser.js"
NACL = ROOT / "tests" / "fixtures" / "structures" / "synthetic_nacl.cif"

# A browser once read 32.256 for this frame, past the old ``< 32`` cap.
# That reading is not a second reference: on some interpreters it is the
# Fit box, and on others it is not. The cases below use the measured box.
PLOT_1280 = (1280.0, 800.0)


def _problem(span: float, server_span: float | None = None) -> str | None:
    width, height = PLOT_1280
    return elongated_span_problem(
        span,
        server_span=span if server_span is None else server_span,
        plot_width=width,
        plot_height=height,
    )


def test_cell_extent_matches_the_public_nacl_fixture_and_the_browser_repeat():
    line = next(
        item for item in NACL.read_text(encoding="utf-8").splitlines() if "_cell_length_a" in item
    )
    assert float(line.split()[-1]) == NACL_A_ANGSTROM
    source = MATRIX.read_text(encoding="utf-8")
    assert "params: {a: 4, b: 1, c: 1}" in source
    assert ELONGATED_A_REPEAT == 4
    assert ELONGATED_CELL_EXTENT == NACL_A_ANGSTROM * ELONGATED_A_REPEAT


def test_expected_span_is_the_server_fit_box():
    expected = expected_elongated_span()
    assert expected > ELONGATED_CELL_EXTENT
    assert expected == expected_elongated_span()


def test_the_server_fit_box_is_inside_the_frame_tolerance():
    expected = expected_elongated_span()
    width, height = PLOT_1280
    assert _problem(expected) is None
    pixel = expected / min(width, height)
    assert span_slack(expected, width, height) >= pixel
    assert _problem(expected + pixel, expected) is None


def test_a_range_that_crops_the_supercell_fails_even_if_paint_matches_the_server():
    cropped = ELONGATED_CELL_EXTENT * 0.5
    problem = _problem(cropped)
    assert problem is not None
    assert "does not contain" in problem


def test_agreed_span_above_the_cell_but_short_of_the_fit_fails():
    """Both sides can agree and still sit short of the measured Fit box.

    Two frame tolerances under that box is still wider than the cell, so
    the cell-extent gate does not fire. The painted span matches the
    server span, and the fit-box check is what rejects the pair.
    """

    expected = expected_elongated_span()
    slack = span_slack(expected, *PLOT_1280)
    short = expected - 2.0 * slack
    assert short > ELONGATED_CELL_EXTENT
    assert expected - short > slack
    problem = _problem(short)
    assert problem is not None
    assert "fitted span" in problem
    assert "does not contain" not in problem


def test_agreed_span_larger_than_the_fit_fails():
    """Both sides can agree on a box wider than the Fit action stored.

    Two frame tolerances over the measured box is the miss. A historical
    browser reading of 32.256 is not used as this value, because that
    reading can be the box itself.
    """

    expected = expected_elongated_span()
    slack = span_slack(expected, *PLOT_1280)
    wide = expected + 2.0 * slack
    assert wide - expected > slack
    problem = _problem(wide)
    assert problem is not None
    assert "fitted span" in problem


def test_a_painted_span_far_from_a_matching_server_fit_fails():
    expected = expected_elongated_span()
    problem = _problem(expected * 2.0, expected)
    assert problem is not None
    assert "frame tolerance" in problem


def test_slack_grows_when_the_short_side_shrinks():
    expected = expected_elongated_span()
    phone = span_slack(expected, 360, 120)
    desktop = span_slack(expected, *PLOT_1280)
    assert phone > desktop > 0
    # The agreement cases sit two desktop tolerances off the box.
    # A shorter frame widens the allowance, and that wider allowance
    # still has to reject those cases.
    assert phone < 2.0 * desktop
