"""Capture scientific diagnostics without leaking a process-global warning hook."""

from __future__ import annotations

import threading
import warnings

from mat_viewer.operations.scientific_warnings import capture_scientific_warnings


def test_capture_is_isolated_across_threads():
    started = threading.Event()
    release = threading.Event()
    outside = []

    def other():
        started.set()
        assert release.wait(5)
        with warnings.catch_warnings(record=True) as recorded:
            warnings.simplefilter("always")
            warnings.warn("from-other-thread", UserWarning)
            outside.extend(str(item.message) for item in recorded)

    worker = threading.Thread(target=other)
    worker.start()
    assert started.wait(5)
    with capture_scientific_warnings() as captured:
        warnings.warn("from-capturing-thread", UserWarning)
        release.set()
        worker.join(5)
        assert not worker.is_alive()
    messages = [row["message"] for row in captured]
    assert any("from-capturing-thread" in message for message in messages)
    assert all("from-other-thread" not in message for message in messages)
    assert outside == ["from-other-thread"]


def test_capture_does_not_leave_an_always_filter_behind():
    before = list(warnings.filters)
    with capture_scientific_warnings() as captured:
        warnings.warn("inside-capture", UserWarning)
    assert [row["message"] for row in captured] == ["inside-capture"]
    assert list(warnings.filters) == before
