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

# A previous browser read of this frame was 32.256, past the old ``< 32``
# cap. That number is not the Fit data box. It is the too-large collusion
# case below.
STALE_WIDE_SPAN = 32.256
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
    # The retired cap was 32. The live box sits under it, so a hard
    # ``< 32`` check is not what accepts this frame.
    assert ELONGATED_CELL_EXTENT < expected < 32.0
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
    """Both sides can agree and still crop the fitted frame.

    One angstrom past the 22.56 Å cell is enough to pass the cell-extent
    gate and, previously, the painted-versus-server gate. It is not the
    Fit box.
    """

    expected = expected_elongated_span()
    slack = span_slack(expected, *PLOT_1280)
    for short in (ELONGATED_CELL_EXTENT + 1.0, 24.0):
        assert ELONGATED_CELL_EXTENT < short < expected
        assert expected - short > slack
        problem = _problem(short)
        assert problem is not None
        assert "fitted span" in problem


def test_agreed_span_larger_than_the_fit_fails():
    """Both sides can agree on a box the Fit action did not produce.

    32.256 is the stale painted reading that the old ``< 32`` cap
    rejected. Agreement with the server no longer makes it the fit.
    """

    expected = expected_elongated_span()
    slack = span_slack(expected, *PLOT_1280)
    # 30 is still inside the rough 23–30 band and already past the box.
    for wide in (30.0, STALE_WIDE_SPAN, expected * 2.0):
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
    desktop = span_slack(expected, 1280, 800)
    assert phone > desktop > 0
    # A phone-sized frame still cannot absorb a multi-angstrom miss.
    assert phone < expected - (ELONGATED_CELL_EXTENT + 1.0)
    assert phone < STALE_WIDE_SPAN - expected
