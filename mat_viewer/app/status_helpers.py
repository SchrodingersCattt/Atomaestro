from __future__ import annotations

from typing import Any

from .. import perf_log


# Resetting dcc.Interval.n_intervals leaves an enabled interval on its old
# schedule. Cancel the browser timer on each delivery, even for repeated text.
# Clearing the banner locally also prevents late server dismissals.
SCHEDULE_STATUS_DISMISS = """
function(message, previous) {
    window.clearTimeout(previous);
    if (!message) return null;
    return window.setTimeout(function() {
        window.dash_clientside.set_props("status-banner", {
            children: "", className: "status-banner status-banner--idle"
        });
    }, 5000);
}
"""


def status_banner_class(level: str = "info") -> str:
    return f"status-banner status-banner--{level}"


def classify_status_level(message: Any) -> str:
    text = str(message or "")
    lowered = text.lower()
    if "failed" in lowered or "error" in lowered:
        return "error"
    if "must" in lowered or "warning" in lowered:
        return "warning"
    return "success"


def status_banner_payload(message: Any) -> tuple[str, str]:
    text = str(message or "")
    return text, status_banner_class(classify_status_level(text))


def callback_error_message(prefix: str, exc: BaseException, *, max_length: int = 240) -> str:
    text = str(exc) or exc.__class__.__name__
    if len(text) > max_length:
        text = text[: max_length - 3] + "..."
    return f"{prefix} failed: {text}"


def emit_legacy_status(message: str, *, callback_ctx: Any = None) -> None:
    if callback_ctx is None:
        from .shared import callback_context as callback_ctx
    try:
        callback_ctx.set_props("status", {"children": message})
    except Exception:
        # Dash < 2.17 lacks set_props; callers still log to perf-log.
        pass


def surface_callback_error(prefix: str, exc: BaseException, *, callback_ctx: Any = None) -> str:
    message = callback_error_message(prefix, exc)
    emit_legacy_status(message, callback_ctx=callback_ctx)
    perf_log.record(
        "callback:editor_error",
        duration_ms=0.0,
        kind="cb",
        info={"prefix": prefix, "error": str(exc) or exc.__class__.__name__, "type": exc.__class__.__name__},
    )
    return message


__all__ = [
    "SCHEDULE_STATUS_DISMISS",
    "callback_error_message",
    "classify_status_level",
    "emit_legacy_status",
    "status_banner_class",
    "status_banner_payload",
    "surface_callback_error",
]
