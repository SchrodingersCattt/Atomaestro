"""Collect MolCrysKit diagnostics on the calling worker thread.

The warning hook is installed only while a capture is active and is restored
to the previous ``warnings.warn`` when the last capture exits. Importing this
module does not replace the process warning functions.

The dispatcher is never saved as the function to restore. If other code
replaces ``warnings.warn`` during a capture and later puts the dispatcher
back, the next capture keeps the earlier saved function instead of saving the
dispatcher, which would make it call itself.
"""
from __future__ import annotations

import logging
import threading
import warnings
from contextlib import contextmanager
from functools import wraps

_MCK_LOGGER = "molcrys_kit"
_NOISE_WARNINGS = (DeprecationWarning, PendingDeprecationWarning, FutureWarning)
_HOOK_LOCK = threading.Lock()
_CAPTURE_DEPTH = 0
_SAVED_WARN = None
_SAVED_WARN_EXPLICIT = None
# Fallbacks when no saved function is usable. Reading them does not install
# anything.
_IMPORT_WARN = warnings.warn
_IMPORT_WARN_EXPLICIT = warnings.warn_explicit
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
        self._stacks: dict[int, list[list[logging.LogRecord]]] = {}
        self._lock = threading.Lock()

    def register(self, thread_id: int) -> None:
        """Push a bucket. An inner capture does not erase the outer one."""

        with self._lock:
            self._stacks.setdefault(thread_id, []).append([])

    def take(self, thread_id: int) -> list[logging.LogRecord]:
        with self._lock:
            stack = self._stacks.get(thread_id)
            if not stack:
                return []
            current = stack.pop()
            if not stack:
                self._stacks.pop(thread_id, None)
            return current

    def emit(self, record: logging.LogRecord) -> None:
        with self._lock:
            stack = self._stacks.get(record.thread)
            if stack:
                stack[-1].append(record)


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


def _usable(saved, dispatcher, fallback):
    """The function a dispatcher forwards to. Never the dispatcher itself."""

    return saved if saved is not None and saved is not dispatcher else fallback


def _dispatch_warn(message, category=None, stacklevel=1, source=None, **kwargs):
    if getattr(_THREAD_WARNINGS, "items", None) is not None:
        _record(message, category)
        return None
    target = _usable(_SAVED_WARN, _dispatch_warn, _IMPORT_WARN)
    return target(
        message, category=category, stacklevel=stacklevel + 1, source=source, **kwargs
    )


def _dispatch_warn_explicit(
    message, category, filename, lineno, module=None, registry=None, module_globals=None, source=None, **kwargs
):
    if getattr(_THREAD_WARNINGS, "items", None) is not None:
        _record(message, category, filename, lineno)
        return None
    target = _usable(_SAVED_WARN_EXPLICIT, _dispatch_warn_explicit, _IMPORT_WARN_EXPLICIT)
    return target(
        message, category, filename, lineno, module=module, registry=registry,
        module_globals=module_globals, source=source, **kwargs
    )


def _restorable(current, saved, dispatcher, fallback):
    """Pick the function to restore later. The dispatcher is never chosen."""

    if current is not dispatcher:
        return current
    return _usable(saved, dispatcher, fallback)


def _acquire_hook() -> None:
    """Route warnings only while at least one capture is open."""

    global _CAPTURE_DEPTH, _SAVED_WARN, _SAVED_WARN_EXPLICIT
    with _HOOK_LOCK:
        if _CAPTURE_DEPTH == 0:
            _SAVED_WARN = _restorable(
                warnings.warn, _SAVED_WARN, _dispatch_warn, _IMPORT_WARN
            )
            _SAVED_WARN_EXPLICIT = _restorable(
                warnings.warn_explicit,
                _SAVED_WARN_EXPLICIT,
                _dispatch_warn_explicit,
                _IMPORT_WARN_EXPLICIT,
            )
            warnings.warn = _dispatch_warn
            warnings.warn_explicit = _dispatch_warn_explicit
            logging.getLogger(_MCK_LOGGER).addHandler(_LOG_HUB)
        _CAPTURE_DEPTH += 1


def _release_hook() -> None:
    global _CAPTURE_DEPTH
    with _HOOK_LOCK:
        _CAPTURE_DEPTH -= 1
        if _CAPTURE_DEPTH == 0:
            # Restore only our own hook. A function another owner installed
            # during the capture stays in place; that owner restores it.
            if warnings.warn is _dispatch_warn:
                warnings.warn = _SAVED_WARN
            if warnings.warn_explicit is _dispatch_warn_explicit:
                warnings.warn_explicit = _SAVED_WARN_EXPLICIT
            logging.getLogger(_MCK_LOGGER).removeHandler(_LOG_HUB)


@contextmanager
def capture_scientific_warnings():
    captured: list[dict[str, str]] = []
    thread_id = threading.get_ident()
    previous = getattr(_THREAD_WARNINGS, "items", None)
    _acquire_hook()
    _THREAD_WARNINGS.items = []
    _LOG_HUB.register(thread_id)
    try:
        yield captured
    finally:
        caught = list(getattr(_THREAD_WARNINGS, "items", []) or [])
        _THREAD_WARNINGS.items = previous
        records = _LOG_HUB.take(thread_id)
        _release_hook()
    captured.extend(
        {"source": "molcrys_kit", "category": record.levelname, "message": record.getMessage()}
        for record in records
    )
    captured.extend(
        {"source": "molcrys_kit", "category": item.category.__name__, "message": str(item.message)}
        for item in caught
        if not issubclass(item.category, _NOISE_WARNINGS)
    )
