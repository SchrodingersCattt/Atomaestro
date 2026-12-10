"""Process-local session limits.

Dash scene state, the figure journal, and the poll fence live in one
process. A second worker would serve a different memory image and drop
or duplicate those events.
"""

from __future__ import annotations

import os


_WORKER_ENV = ("WEB_CONCURRENCY", "MATTERVIS_WORKERS", "GUNICORN_WORKERS")


def refuse_multiworker_session() -> None:
    """Refuse a configuration that would fork this process's session."""
    for key in _WORKER_ENV:
        raw = os.environ.get(key)
        if raw is None or str(raw).strip() == "":
            continue
        try:
            count = int(str(raw).strip())
        except ValueError:
            continue
        if count > 1:
            raise RuntimeError(
                f"{key}={count} is not supported. Atomaestro keeps Dash session "
                "state in one process. Start a single worker."
            )
