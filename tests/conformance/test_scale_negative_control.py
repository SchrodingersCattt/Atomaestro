"""Negative control: a backend with fixed-pixel geometry must fail.

``ConstantPixelAdapter`` places centres correctly at every scale but
draws every atom 32 px wide and every bond 8 px wide, the canonical
values at 40 px/A. The shared checks must accept it at 40 px/A (so the
control is not failing for an unrelated reason) and reject it with the
measured and expected numbers at every other scale.
"""

from __future__ import annotations

import pytest

from tests.conformance.checks import (
    check_atom_diameter,
    check_bond_width,
    check_separation,
    check_zoom_ratio,
)
from tests.conformance.fixtures import CASES_BY_ID
from tests.conformance.harness import run_check
from tests.conformance.measure import Measurement
from tests.conformance.oracle import expected_for

FIXED_ATOM_PX = 32.0
FIXED_BOND_PX = 8.0


def constant_pixel_adapter(case) -> Measurement:
    expected = expected_for(case.camera(), case.fixture)
    return Measurement(
        separation_px=expected.separation_px,
        atom_diameter_px=(FIXED_ATOM_PX, FIXED_ATOM_PX),
        bond_width_px=FIXED_BOND_PX,
        cell_edge_px=expected.cell_edge_px,
        abs_tolerance_px=2.0,
        tolerance_reason="same tolerance as the raster adapters",
    )


def _check(case_id, check):
    case = CASES_BY_ID[case_id]
    expected = expected_for(case.camera(), case.fixture)
    measurement = constant_pixel_adapter(case)
    if check is check_zoom_ratio:
        reference = CASES_BY_ID[case.zoom_reference]
        return check(
            measurement,
            expected,
            constant_pixel_adapter(reference),
            expected_for(reference.camera(), reference.fixture),
        )
    return check(measurement, expected)


def test_constant_pixel_sizes_pass_only_at_their_calibration_scale():
    assert _check("base_40", check_atom_diameter).ok
    assert _check("base_40", check_bond_width).ok
    assert _check("base_40", check_separation).ok


@pytest.mark.parametrize(
    ("case_id", "check", "measured", "expected"),
    [
        ("zoom_in_80", check_atom_diameter, 32.0, 64.0),
        ("zoom_in_80", check_bond_width, 8.0, 16.0),
        ("zoom_out_20", check_atom_diameter, 32.0, 16.0),
        ("extreme_4", check_atom_diameter, 32.0, 3.2),
        ("extreme_400", check_bond_width, 8.0, 80.0),
        ("zoom_in_80", check_zoom_ratio, 1.0, 2.0),
    ],
)
def test_constant_pixel_sizes_fail_with_numbers(case_id, check, measured, expected):
    result = _check(case_id, check)
    assert not result.ok
    assert result.measured == pytest.approx(measured, abs=1e-9)
    assert result.expected == pytest.approx(expected, rel=1e-9)
    message = result.message()
    assert "FAIL" in message
    assert f"{measured:.2f}" in message and f"{expected:.2f}" in message


def test_harness_rejects_the_constant_adapter():
    """Through the same entry point the backend matrices use."""

    def measurer(backend_id, case_id):
        return constant_pixel_adapter(CASES_BY_ID[case_id])

    with pytest.raises(AssertionError, match=r"atom_diameter: FAIL: measured 32\.00 vs expected 64\.00"):
        run_check("negative_control", "zoom_in_80", "atom_diameter", lambda *args: None, measurer=measurer)
