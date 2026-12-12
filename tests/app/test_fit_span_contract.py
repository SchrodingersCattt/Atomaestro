"""Painted elongated spans stay inside the fixed cap and on the Fit box."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

import fit_span_contract
from fit_span_contract import (
    ELONGATED_A_REPEAT,
    ELONGATED_BOXED_FIT_SPAN_ANGSTROM,
    ELONGATED_CELL_EXTENT,
    ELONGATED_SPAN_MAX_ANGSTROM,
    ELONGATED_SPAN_MIN_ANGSTROM,
    NACL_A_ANGSTROM,
    REFERENCE_PLOT,
    elongated_span_problem,
    expected_elongated_span,
    measure_elongated_fit,
    reference_fit_problem,
    span_slack,
)

ROOT = Path(__file__).resolve().parents[2]
MATRIX = Path(__file__).resolve().parent / "fit_projection_matrix_browser.js"
NACL = ROOT / "tests" / "fixtures" / "structures" / "synthetic_nacl.cif"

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


def test_boxed_anchor_separates_the_boxed_fit_from_the_unboxed_one():
    anchor = ELONGATED_BOXED_FIT_SPAN_ANGSTROM
    slack = span_slack(anchor, *REFERENCE_PLOT)
    assert ELONGATED_CELL_EXTENT < anchor - slack
    assert anchor + slack < ELONGATED_SPAN_MAX_ANGSTROM
    # About 32.2 Å is the same Fit without the cell box.
    assert 32.2 - anchor > slack


def test_expected_span_is_a_fresh_boxed_fit_not_only_the_cached_value():
    """The cached reference matches a new, uncached Fit with the box stored.

    Comparing the cache with itself proved nothing. This runs Fit again
    on a fresh backend, checks the server held ``unit_cell_box`` when Fit
    ran, and anchors that span to the boxed Fit.
    """

    record = measure_elongated_fit()
    assert "unit_cell_box" in record["display_options"], record
    assert record["display_mode"] == "unit_cell", record
    assert reference_fit_problem(record) is None, record
    anchor = ELONGATED_BOXED_FIT_SPAN_ANGSTROM
    assert abs(record["span"] - anchor) <= span_slack(anchor, *REFERENCE_PLOT), record
    expected = expected_elongated_span()
    assert math.isclose(expected, record["span"], rel_tol=1e-9, abs_tol=1e-9), (expected, record)
    assert ELONGATED_SPAN_MIN_ANGSTROM < expected < ELONGATED_SPAN_MAX_ANGSTROM


def test_boxed_fit_is_independent_of_parallel_contact_order(monkeypatch):
    """ASE sorts by i only. Visiting larger j first used to yield 32.256 Å."""
    import molcrys_kit.io.cif as cif
    import numpy as np

    original = cif.neighbor_list

    def larger_neighbours_first(quantities, *args, **kwargs):
        columns = original(quantities, *args, **kwargs)
        if quantities != "ijdDS":
            return columns
        i, j, _, _, shift = columns
        order = np.lexsort((shift[:, 2], shift[:, 1], shift[:, 0], -j, i))
        return tuple(column[order] for column in columns)

    monkeypatch.setattr(cif, "neighbor_list", larger_neighbours_first)
    measured = measure_elongated_fit()
    assert measured["show_unit_cell"] is True, measured
    assert reference_fit_problem(measured) is None, measured


def test_a_reference_fit_without_the_stored_cell_box_is_refused():
    problem = reference_fit_problem(
        {
            "span": ELONGATED_BOXED_FIT_SPAN_ANGSTROM,
            "display_options": ["axes"],
            "display_mode": "unit_cell",
        }
    )
    assert problem is not None
    assert "without unit_cell_box" in problem


def test_a_reference_fit_that_lost_the_box_is_refused_by_the_anchor():
    """The option can be stored and the Fit can still frame the bare cell."""

    problem = reference_fit_problem(
        {
            "span": 32.256,
            "display_options": ["unit_cell_box"],
            "display_mode": "unit_cell",
        }
    )
    assert problem is not None
    assert "boxed Fit span" in problem


def test_expected_span_raises_instead_of_caching_an_unboxed_reference(monkeypatch):
    monkeypatch.setattr(fit_span_contract, "_EXPECTED_ELONGATED_SPAN", None)
    monkeypatch.setattr(
        fit_span_contract,
        "measure_elongated_fit",
        lambda: {
            "span": 32.256,
            "display_options": ["unit_cell_box"],
            "display_mode": "unit_cell",
        },
    )
    with pytest.raises(RuntimeError, match="boxed Fit span"):
        fit_span_contract.expected_elongated_span()
    assert fit_span_contract._EXPECTED_ELONGATED_SPAN is None


def test_the_server_fit_box_is_inside_the_frame_tolerance():
    expected = expected_elongated_span()
    width, height = PLOT_1280
    assert _problem(expected) is None
    pixel = expected / min(width, height)
    assert span_slack(expected, width, height) >= pixel
    assert _problem(expected + pixel, expected) is None


def test_painted_32_256_fails_the_fixed_32_angstrom_cap_even_if_the_server_matches(
    monkeypatch,
):
    """32.256 Å stays illegal when the server span is the same number.

    The cap rejects that painted span before the Fit box is computed,
    even when the server measured the same width. The result does
    not depend on what the in-process Fit action returns.
    """

    assert ELONGATED_SPAN_MIN_ANGSTROM == 18.0
    assert ELONGATED_SPAN_MAX_ANGSTROM == 32.0

    def _fit_box_must_not_be_consulted():
        raise AssertionError("fixed cap must reject before the Fit box is computed")

    monkeypatch.setattr(
        "fit_span_contract.expected_elongated_span",
        _fit_box_must_not_be_consulted,
    )
    problem = elongated_span_problem(
        32.256,
        server_span=32.256,
        plot_width=1280,
        plot_height=800,
    )
    assert problem is not None
    assert "fixed 32 Å cap" in problem
    for edge in (ELONGATED_SPAN_MIN_ANGSTROM, ELONGATED_SPAN_MAX_ANGSTROM):
        edge_problem = elongated_span_problem(
            edge,
            server_span=edge,
            plot_width=1280,
            plot_height=800,
        )
        assert edge_problem is not None
        assert "fixed 32 Å cap" in edge_problem


def test_a_range_that_crops_the_supercell_fails_even_if_paint_matches_the_server():
    # Above the lower cap, so the cell-extent gate is what rejects it.
    cropped = ELONGATED_CELL_EXTENT - 1.0
    assert ELONGATED_SPAN_MIN_ANGSTROM < cropped <= ELONGATED_CELL_EXTENT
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
    assert ELONGATED_SPAN_MIN_ANGSTROM < short < ELONGATED_SPAN_MAX_ANGSTROM
    assert short > ELONGATED_CELL_EXTENT
    assert expected - short > slack
    problem = _problem(short)
    assert problem is not None
    assert "fitted span" in problem
    assert "does not contain" not in problem


def test_agreed_span_larger_than_the_fit_fails():
    """Both sides can agree on a box wider than the Fit action stored.

    Two frame tolerances over the measured box is still inside the fixed
    cap. The fit-box check is what rejects the pair. A painted span at
    or above 32 Å is a separate failure, and matching the server span
    does not make it legal.
    """

    expected = expected_elongated_span()
    slack = span_slack(expected, *PLOT_1280)
    wide = expected + 2.0 * slack
    assert ELONGATED_SPAN_MIN_ANGSTROM < wide < ELONGATED_SPAN_MAX_ANGSTROM
    assert wide - expected > slack
    problem = _problem(wide)
    assert problem is not None
    assert "fitted span" in problem


def test_a_painted_span_far_from_a_matching_server_fit_fails():
    expected = expected_elongated_span()
    painted = ELONGATED_CELL_EXTENT + 1.0
    assert ELONGATED_SPAN_MIN_ANGSTROM < painted < ELONGATED_SPAN_MAX_ANGSTROM
    assert abs(painted - expected) > span_slack(expected, *PLOT_1280)
    problem = _problem(painted, expected)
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
