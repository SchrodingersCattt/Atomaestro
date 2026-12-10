from __future__ import annotations

from mat_viewer.app.callbacks_candidates import _empty_result_status
from mat_viewer.app.callbacks_disorder import _coerce_count, _replica_rows


def test_disorder_count_controls_keep_safe_limits():
    assert _coerce_count(0) == 1
    assert _coerce_count(-3) == 1
    assert _coerce_count(5) == 5
    assert _coerce_count(1000) == 128


def test_no_disorder_result_has_explicit_ui_message():
    rows = _replica_rows([], status="no_disorder")

    assert len(rows) == 1
    assert "No SHELX-style disorder replicas found" in str(rows[0].children)


def test_failure_and_empty_degraded_are_not_described_as_ordered():
    failure = _replica_rows([], status="failure")
    degraded = _replica_rows([], status="degraded")

    assert "not treated as ordered" in str(failure[0].children)
    assert "No SHELX-style disorder replicas found" not in str(failure[0].children)
    assert "no ordered candidates" in str(degraded[0].children)
    assert "No SHELX-style disorder replicas found" not in str(degraded[0].children)


def test_recorded_candidates_with_no_rows_are_not_shown_as_ordered():
    result = {"candidates": [], "resolution": "candidates", "warnings": []}

    status = _empty_result_status(result)
    rows = _replica_rows([], status=status)
    text = str(rows[0].children)

    assert status == "candidates"
    assert "no rows were returned" in text
    assert "No SHELX-style disorder replicas found" not in text
