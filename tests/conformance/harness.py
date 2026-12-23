"""Parametrization, measurement cache and reporting for the shared checks."""

from __future__ import annotations

from functools import lru_cache
import json

import pytest

from . import ledger
from .backends import BACKENDS_BY_ID
from .checks import CHECKS, SINGLE_CHECKS, check_zoom_ratio
from .fixtures import CASES, CASES_BY_ID, ScaleCase
from .measure import Measurement, NotMeasurable
from .oracle import expected_for

REPORT_PROPERTY = "scale_conformance"
# Case used when a backend has no adapter: one test per check is enough to
# hold the ledger entry.
UNADAPTED_CASE = "base_40"


def applicable(backend_id: str, case: ScaleCase, check: str) -> bool:
    backend = BACKENDS_BY_ID[backend_id]
    if backend.adapter is None and backend.module is None:
        return case.case_id == UNADAPTED_CASE
    if backend.cases is not None and case.case_id not in backend.cases:
        return False
    if case.projection == "perspective" and not backend.perspective:
        return False
    if case.export_scale != 1 and not backend.export_scale:
        return False
    if check == "cell_edge" and case.projection != "orthographic":
        return False
    if check == "zoom_ratio" and case.zoom_reference is None:
        return False
    return True


def combinations(backend_id: str) -> list[tuple[str, str]]:
    return [
        (case.case_id, check)
        for case in CASES
        for check in CHECKS
        if applicable(backend_id, case, check)
    ]


# Combinations run outside the per-case matrix (see test_scale_cross_panel.py
# and test_scale_webgl_browser.py); listed here so the ledger test sees them.
EXTRA_COMBINATIONS: tuple[tuple[str, str, str], ...] = tuple(
    (renderer, case_id, "cross_panel")
    for renderer in ("cpu_raster", "matplotlib")
    for case_id in ("linked_same_size", "linked_different_size", "linked_zoom_different_size")
)


def all_combinations() -> list[tuple[str, str, str]]:
    """Every ``(backend, case, check)`` the suite generates."""
    combos = [
        (backend_id, case_id, check)
        for backend_id in BACKENDS_BY_ID
        for case_id, check in combinations(backend_id)
    ]
    return combos + list(EXTRA_COMBINATIONS)


def matrix_params(backend_id: str) -> list:
    return [
        pytest.param(
            case_id,
            check,
            id=f"{case_id}-{check}",
            marks=ledger.marks_for(backend_id, case_id, check),
        )
        for case_id, check in combinations(backend_id)
    ]


@lru_cache(maxsize=None)
def measure(backend_id: str, case_id: str) -> Measurement:
    adapter = BACKENDS_BY_ID[backend_id].adapter
    if adapter is None:
        raise NotMeasurable(ledger.NO_ADAPTER)
    return adapter(CASES_BY_ID[case_id])


def recorder(request):
    """Append report properties to the test item.

    Same effect as the ``record_property`` fixture, which warns (an error
    under this suite's warning filter) when ``--junitxml`` uses xunit2, as
    the CI browser job does.
    """
    return lambda name, value: request.node.user_properties.append((name, value))


def record(record_property, backend_id: str, case_id: str, check: str, payload: dict) -> None:
    record_property(
        REPORT_PROPERTY,
        json.dumps({"backend": backend_id, "case": case_id, "check": check, **payload}, default=float),
    )


def run_check(backend_id: str, case_id: str, check: str, record_property, *, measurer=measure) -> None:
    """Measure, compare with the oracle, record the numbers, assert."""
    case = CASES_BY_ID[case_id]
    expected = expected_for(case.camera(), case.fixture)
    try:
        measurement = measurer(backend_id, case_id)
        if check == "zoom_ratio":
            reference_case = CASES_BY_ID[case.zoom_reference]
            result = check_zoom_ratio(
                measurement,
                expected,
                measurer(backend_id, reference_case.case_id),
                expected_for(reference_case.camera(), reference_case.fixture),
            )
        else:
            result = SINGLE_CHECKS[check](measurement, expected)
    except NotMeasurable as exc:
        record(record_property, backend_id, case_id, check, {"ok": False, "not_measurable": str(exc)})
        pytest.fail(f"{backend_id} {case_id} {check}: not measurable: {exc}")
    except AssertionError as exc:
        # The output could not be measured at all (for example a missing
        # atom). Record it so the report shows why, then fail.
        record(record_property, backend_id, case_id, check, {"ok": False, "not_measurable": f"output: {exc}"})
        raise
    record(
        record_property,
        backend_id,
        case_id,
        check,
        {
            "ok": result.ok,
            "measured": result.measured,
            "expected": result.expected,
            "tolerance": result.tolerance,
            "detail": result.detail,
            "measurement": measurement.as_dict(),
        },
    )
    assert result.ok, f"{backend_id} {case_id}: {result.message()}"
