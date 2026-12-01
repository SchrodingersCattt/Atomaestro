"""Collect MolCrysKit diagnostics on the calling worker thread."""
from __future__ import annotations

import logging
import threading
import warnings
from contextlib import contextmanager
from functools import wraps

_MCK_LOGGER = "molcrys_kit"
_NOISE_WARNINGS = (DeprecationWarning, PendingDeprecationWarning, FutureWarning)
# ``warnings.catch_warnings`` swaps process-global state, so concurrent
# enter/exit pairs can leave a stale "always" filter behind. Calls are
# serialized around that window only; commit/CIF work runs outside it.
_CAPTURE_LOCK = threading.RLock()


def attach_scientific_warnings(adapter):
    """Include upstream diagnostics in a workbench adapter's result manifest."""
    @wraps(adapter)
    def run(*args, **kwargs):
        with capture_scientific_warnings() as diagnostics:
            result = adapter(*args, **kwargs)
        result.warnings.extend(diagnostics)
        return result
    return run


class _LogCapture(logging.Handler):
    """Collect WARNING+ records emitted by the thread that owns this capture.

    A record from any other thread is not attributed to this request.
    """

    def __init__(self, thread_id: int) -> None:
        super().__init__(level=logging.WARNING)
        self.thread_id = thread_id
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        if record.thread == self.thread_id:
            self.records.append(record)


class _WarningCapture:
    """Record warnings raised by the owning thread; pass others through.

    Installed as ``warnings.showwarning`` inside ``catch_warnings``. Warnings
    from other threads go to the previous handler unchanged.
    """

    def __init__(self, thread_id: int, previous) -> None:
        self.thread_id = thread_id
        self.previous = previous
        self.items: list[warnings.WarningMessage] = []

    def __call__(self, message, category, filename, lineno, file=None, line=None) -> None:
        if threading.get_ident() == self.thread_id:
            self.items.append(warnings.WarningMessage(message, category, filename, lineno, file, line))
        else:
            self.previous(message, category, filename, lineno, file, line)


@contextmanager
def capture_scientific_warnings():
    captured: list[dict[str, str]] = []
    thread_id = threading.get_ident()
    handler = _LogCapture(thread_id)
    logger = logging.getLogger(_MCK_LOGGER)
    with _CAPTURE_LOCK:
        logger.addHandler(handler)
        try:
            with warnings.catch_warnings():
                recorder = _WarningCapture(thread_id, warnings.showwarning)
                warnings.showwarning = recorder
                warnings.simplefilter("always")
                yield captured
        finally:
            logger.removeHandler(handler)
    caught = recorder.items
    captured.extend(
        {"source": "molcrys_kit", "category": record.levelname, "message": record.getMessage()}
        for record in handler.records
    )
    captured.extend(
        {"source": "molcrys_kit", "category": item.category.__name__, "message": str(item.message)}
        for item in caught
        if not issubclass(item.category, _NOISE_WARNINGS)
    )
