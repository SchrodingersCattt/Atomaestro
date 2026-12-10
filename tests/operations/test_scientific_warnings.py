"""Capture scientific diagnostics without leaking a process-global warning hook."""

from __future__ import annotations

import logging
import threading
import warnings

from mat_viewer.operations.scientific_warnings import capture_scientific_warnings

_WARN_AT_IMPORT = warnings.warn


def test_module_import_did_not_replace_warnings_warn():
    assert warnings.warn is _WARN_AT_IMPORT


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
    original = warnings.warn
    with capture_scientific_warnings() as captured:
        warnings.warn("inside-capture", UserWarning)
        assert warnings.warn is not original
    assert [row["message"] for row in captured] == ["inside-capture"]
    assert list(warnings.filters) == before
    assert warnings.warn is original


def test_nested_capture_restores_the_outer_bucket_and_the_hook():
    original = warnings.warn
    with capture_scientific_warnings() as outer:
        warnings.warn("outer-only", UserWarning)
        with capture_scientific_warnings() as inner:
            warnings.warn("inner-only", UserWarning)
        warnings.warn("outer-again", UserWarning)
    assert warnings.warn is original
    assert [row["message"] for row in inner] == ["inner-only"]
    assert [row["message"] for row in outer] == ["outer-only", "outer-again"]


def test_nested_capture_keeps_outer_molcryskit_log_records():
    log = logging.getLogger("molcrys_kit")
    previous = log.level
    log.setLevel(logging.WARNING)
    try:
        with capture_scientific_warnings() as outer:
            log.warning("outer-log-1")
            with capture_scientific_warnings() as inner:
                log.warning("inner-log")
            log.warning("outer-log-2")
    finally:
        log.setLevel(previous)

    assert [row["message"] for row in inner] == ["inner-log"]
    assert [row["message"] for row in outer] == ["outer-log-1", "outer-log-2"]


def test_dispatcher_is_never_saved_as_the_function_to_restore():
    original = warnings.warn
    try:
        with capture_scientific_warnings():
            dispatcher = warnings.warn

            def foreign(message, category=None, stacklevel=1, source=None, **kwargs):
                return dispatcher(message, category, stacklevel + 1, source, **kwargs)

            # Another owner swaps the hook while the capture is open ...
            warnings.warn = foreign
        # ... the capture leaves that owner's function in place ...
        assert warnings.warn is foreign
        # ... and the owner later puts back the function it had saved.
        warnings.warn = dispatcher
        with capture_scientific_warnings() as captured:
            warnings.warn("inside", UserWarning)
        restored = warnings.warn
        with warnings.catch_warnings(record=True) as recorded:
            warnings.simplefilter("always")
            # Saving the dispatcher here used to recurse without end.
            warnings.warn("outside", UserWarning)
    finally:
        warnings.warn = original
    assert restored is original
    assert [row["message"] for row in captured] == ["inside"]
    assert [str(item.message) for item in recorded] == ["outside"]


def test_concurrent_acquire_and_release_restore_the_hook():
    from mat_viewer.operations import scientific_warnings as module

    original = warnings.warn
    workers = 8
    rounds = 25
    barrier = threading.Barrier(workers)
    results: dict[int, list[str]] = {}
    errors: list[BaseException] = []

    def run(index):
        try:
            barrier.wait(5)
            mine = []
            for round_index in range(rounds):
                with capture_scientific_warnings() as captured:
                    warnings.warn(f"worker-{index}-{round_index}", UserWarning)
                mine.extend(row["message"] for row in captured)
            results[index] = mine
        except BaseException as exc:  # reported by the assertion below
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(index,)) for index in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
        assert not thread.is_alive()

    assert errors == []
    for index in range(workers):
        assert results[index] == [f"worker-{index}-{round_index}" for round_index in range(rounds)]
    assert warnings.warn is original
    assert module._CAPTURE_DEPTH == 0
