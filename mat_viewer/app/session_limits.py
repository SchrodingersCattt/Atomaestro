"""Process-local session limits.

Dash scene state, the figure journal, and the poll fence live in one
process. A second worker would serve a different memory image and drop
or duplicate those events.

Tables keyed by a browser page are bounded here. A page reload or a new
tab mints a new client id, so the oldest idle entries belong to pages
that have gone away.
"""

from __future__ import annotations

import os
import shlex
import sys
import threading
from contextlib import contextmanager


_WORKER_ENV = ("WEB_CONCURRENCY", "MATTERVIS_WORKERS", "GUNICORN_WORKERS")
_GUNICORN_WORKER_FLAGS = ("-w", "--workers")

# Entries kept per browser page (intent locks, watched scenes, comparison
# slots). An entry that is in use is never dropped.
CLIENT_TABLE_LIMIT = 256
# Projection tickets are keyed by (client, scene, generation).
PROJECTION_TICKET_LIMIT = 1024


def remember_bounded(table: dict, key, value, limit: int) -> None:
    """Store ``key`` as the newest entry and drop the oldest past ``limit``."""
    table.pop(key, None)
    table[key] = value
    while len(table) > max(1, int(limit)):
        table.pop(next(iter(table)))


class KeyedLocks:
    """One lock per key. Idle keys past ``limit`` are dropped, oldest first.

    A key with a holder or a waiter is kept, so two callers for one key
    always share one lock.
    """

    def __init__(self, limit: int = CLIENT_TABLE_LIMIT):
        self._limit = max(1, int(limit))
        self._guard = threading.Lock()
        self._entries: dict[str, list] = {}

    def __len__(self) -> int:
        with self._guard:
            return len(self._entries)

    @contextmanager
    def hold(self, key):
        name = str(key)
        with self._guard:
            entry = self._entries.pop(name, None) or [threading.Lock(), 0]
            entry[1] += 1
            self._entries[name] = entry
            idle = [item for item, (_lock, users) in self._entries.items() if users == 0]
            for item in idle[: max(0, len(self._entries) - self._limit)]:
                self._entries.pop(item, None)
        try:
            with entry[0]:
                yield
        finally:
            with self._guard:
                entry[1] -= 1


def _worker_count(raw) -> int | None:
    if raw is None or str(raw).strip() == "":
        return None
    try:
        return int(str(raw).strip())
    except ValueError:
        return None


def gunicorn_worker_count(args) -> int | None:
    """Worker count from gunicorn ``-w N``, ``-wN``, ``--workers N`` or ``--workers=N``."""
    args = [str(item) for item in args]
    count = None
    for index, arg in enumerate(args):
        value = None
        if arg in _GUNICORN_WORKER_FLAGS:
            value = args[index + 1] if index + 1 < len(args) else None
        elif arg.startswith("--workers="):
            value = arg.split("=", 1)[1]
        elif arg.startswith("-w") and not arg.startswith("--"):
            value = arg[2:].lstrip("=")
        parsed = _worker_count(value)
        if parsed is not None:
            count = parsed
    return count


def _gunicorn_arguments():
    """``(source, args)`` for each place gunicorn reads its worker count."""
    sources = []
    raw = os.environ.get("GUNICORN_CMD_ARGS")
    if raw:
        try:
            sources.append(("GUNICORN_CMD_ARGS", shlex.split(raw)))
        except ValueError:
            pass
    argv = [str(item) for item in (getattr(sys, "argv", None) or [])]
    if argv and "gunicorn" in argv[0].lower():
        sources.append(("gunicorn command line", argv[1:]))
    return sources


def refuse_multiworker_session() -> None:
    """Refuse a configuration that would fork this process's session.

    A count of 1 is a single worker and is accepted.
    """
    for key in _WORKER_ENV:
        count = _worker_count(os.environ.get(key))
        if count is not None and count > 1:
            raise RuntimeError(
                f"{key}={count} is not supported. Atomaestro keeps Dash session "
                "state in one process. Start a single worker."
            )
    for source, args in _gunicorn_arguments():
        count = gunicorn_worker_count(args)
        if count is not None and count > 1:
            raise RuntimeError(
                f"gunicorn workers={count} ({source}) is not supported. Atomaestro "
                "keeps Dash session state in one process. Start a single worker."
            )
