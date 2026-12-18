"""Shared checks: compare a measurement with the oracle.

Each check returns a :class:`CheckResult` carrying the measured and the
expected numbers, so a failure message, the JSON report and the negative
control all see the same values.
"""

from __future__ import annotations

from dataclasses import dataclass

from .measure import Measurement
from .oracle import Expected

CHECKS = ("separation", "atom_diameter", "bond_width", "cell_edge", "zoom_ratio")


@dataclass(frozen=True)
class CheckResult:
    check: str
    ok: bool
    measured: float | None
    expected: float | None
    tolerance: float | None
    detail: str

    def message(self) -> str:
        verdict = "ok" if self.ok else "FAIL"
        return (
            f"{self.check}: {verdict}: measured {_fmt(self.measured)} vs expected "
            f"{_fmt(self.expected)} (tolerance {_fmt(self.tolerance)}) {self.detail}".rstrip()
        )


def _fmt(value) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def tolerance(measurement: Measurement, expected: float) -> float:
    return measurement.abs_tolerance_px + measurement.rel_tolerance * abs(expected)


def _compare(check: str, measured, expected, measurement: Measurement, detail: str = "") -> CheckResult:
    if measured is None:
        return CheckResult(check, False, None, expected, None, "not drawn or not measurable")
    tol = tolerance(measurement, expected)
    return CheckResult(check, abs(measured - expected) <= tol, measured, expected, tol, detail)


def check_separation(measurement: Measurement, expected: Expected) -> CheckResult:
    return _compare("separation", measurement.separation_px, expected.separation_px, measurement)


def check_atom_diameter(measurement: Measurement, expected: Expected) -> CheckResult:
    if measurement.atom_diameter_px is None:
        return _compare("atom_diameter", None, expected.atom_diameter_px[0], measurement)
    results = [
        _compare("atom_diameter", got, want, measurement, f"(atom {label})")
        for label, got, want in zip("AB", measurement.atom_diameter_px, expected.atom_diameter_px)
    ]
    failed = [result for result in results if not result.ok]
    return failed[0] if failed else results[0]


def check_bond_width(measurement: Measurement, expected: Expected) -> CheckResult:
    return _compare("bond_width", measurement.bond_width_px, expected.bond_width_px, measurement)


def check_cell_edge(measurement: Measurement, expected: Expected) -> CheckResult:
    if expected.cell_edge_px is None:
        raise ValueError("cell edge is only checked under orthographic projection")
    return _compare("cell_edge", measurement.cell_edge_px, expected.cell_edge_px, measurement)


def check_zoom_ratio(
    measurement: Measurement,
    expected: Expected,
    reference: Measurement,
    reference_expected: Expected,
) -> CheckResult:
    """Every structural length must change by the same factor as the scale.

    Compares the measured ratio to the expected one for separation, both
    atom diameters and the bond width. The tolerance is the two absolute
    tolerances propagated into the ratio. The first failing quantity is
    reported.
    """
    pairs = [
        ("separation", measurement.separation_px, reference.separation_px,
         expected.separation_px, reference_expected.separation_px),
        ("bond_width", measurement.bond_width_px, reference.bond_width_px,
         expected.bond_width_px, reference_expected.bond_width_px),
    ]
    if measurement.atom_diameter_px and reference.atom_diameter_px:
        pairs.append(("atom_diameter", measurement.atom_diameter_px[0], reference.atom_diameter_px[0],
                      expected.atom_diameter_px[0], reference_expected.atom_diameter_px[0]))
    first: CheckResult | None = None
    for name, got, ref, want, ref_want in pairs:
        if got is None or ref is None or ref <= 0.0:
            return CheckResult("zoom_ratio", False, None, want / ref_want, None, f"({name} not measurable)")
        ratio = got / ref
        target = want / ref_want
        tol = target * (tolerance(measurement, want) / want + tolerance(reference, ref_want) / ref_want)
        result = CheckResult("zoom_ratio", abs(ratio - target) <= tol, ratio, target, tol, f"({name})")
        if not result.ok:
            return result
        first = first or result
    assert first is not None
    return first


SINGLE_CHECKS = {
    "separation": check_separation,
    "atom_diameter": check_atom_diameter,
    "bond_width": check_bond_width,
    "cell_edge": check_cell_edge,
}
