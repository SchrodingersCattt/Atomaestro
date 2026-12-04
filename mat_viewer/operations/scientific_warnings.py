"""Collect MolCrysKit diagnostics on the calling worker thread."""
from __future__ import annotations

import logging
import threading
import warnings
from contextlib import contextmanager
from functools import wraps

_MCK_LOGGER = "molcrys_kit"
_NOISE_WARNINGS = (DeprecationWarning, PendingDeprecationWarning, FutureWarning)
_HOOK_LOCK = threading.Lock()
_DISPATCH_INSTALLED = False
_ORIGINAL_WARN = warnings.warn
_ORIGINAL_WARN_EXPLICIT = warnings.warn_explicit
_THREAD_WARNINGS = threading.local()


def attach_scientific_warnings(adapter):
    """Include upstream diagnostics in a workbench adapter's result manifest."""
    @wraps(adapter)
    def run(*args, **kwargs):
        with capture_scientific_warnings() as diagnostics:
            result = adapter(*args, **kwargs)
        result.warnings.extend(diagnostics)
        return result
    return run


class _LogHub(logging.Handler):
    """One process-wide handler that attributes records to the capturing thread.

    Records from any other thread are ignored so a concurrent request is not
    charged with another worker's diagnostics.
    """

    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self._buckets: dict[int, list[logging.LogRecord]] = {}
        self._lock = threading.Lock()

    def register(self, thread_id: int) -> None:
        with self._lock:
            self._buckets[thread_id] = []

    def take(self, thread_id: int) -> list[logging.LogRecord]:
        with self._lock:
            return self._buckets.pop(thread_id, [])

    def emit(self, record: logging.LogRecord) -> None:
        with self._lock:
            bucket = self._buckets.get(record.thread)
        if bucket is not None:
            bucket.append(record)


_LOG_HUB = _LogHub()


def _record(message, category, filename="", lineno=0, file=None, line=None) -> None:
    bucket = getattr(_THREAD_WARNINGS, "items", None)
    if bucket is None:
        return
    if isinstance(message, Warning):
        category = message.__class__
    elif category is None:
        category = UserWarning
        message = category(message)
    else:
        message = message if isinstance(message, Warning) else category(message)
    bucket.append(warnings.WarningMessage(message, category, filename, lineno, file, line))


def _dispatch_warn(message, category=None, stacklevel=1, source=None, **kwargs):
    if getattr(_THREAD_WARNINGS, "items", None) is not None:
        _record(message, category)
        return
    return _ORIGINAL_WARN(
        message, category=category, stacklevel=stacklevel + 1, source=source, **kwargs
    )


def _dispatch_warn_explicit(
    message, category, filename, lineno, module=None, registry=None, module_globals=None, source=None, **kwargs
):
    if getattr(_THREAD_WARNINGS, "items", None) is not None:
        _record(message, category, filename, lineno)
        return
    return _ORIGINAL_WARN_EXPLICIT(
        message, category, filename, lineno, module=module, registry=registry,
        module_globals=module_globals, source=source, **kwargs
    )


def _ensure_hooks() -> None:
    """Install process-wide, thread-routing wrappers once. Filters stay untouched."""
    global _DISPATCH_INSTALLED
    with _HOOK_LOCK:
        if not _DISPATCH_INSTALLED:
            warnings.warn = _dispatch_warn
            warnings.warn_explicit = _dispatch_warn_explicit
            logging.getLogger(_MCK_LOGGER).addHandler(_LOG_HUB)
            _DISPATCH_INSTALLED = True


@contextmanager
def capture_scientific_warnings():
    captured: list[dict[str, str]] = []
    thread_id = threading.get_ident()
    _ensure_hooks()
    _THREAD_WARNINGS.items = []
    _LOG_HUB.register(thread_id)
    try:
        yield captured
    finally:
        caught = list(getattr(_THREAD_WARNINGS, "items", []) or [])
        _THREAD_WARNINGS.items = None
        records = _LOG_HUB.take(thread_id)
    captured.extend(
        {"source": "molcrys_kit", "category": record.levelname, "message": record.getMessage()}
        for record in records
    )
    captured.extend(
        {"source": "molcrys_kit", "category": item.category.__name__, "message": str(item.message)}
        for item in caught
        if not issubclass(item.category, _NOISE_WARNINGS)
    )
