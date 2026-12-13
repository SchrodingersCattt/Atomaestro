"""Stop an xdist worker crash from stalling the suite.

pytest-timeout's thread method ends a wedged test with ``os._exit``.
pytest-xdist reports that as ``node down: Not properly terminated`` and,
under ``--dist loadfile``, runs the whole file again on a new worker.
On the Python 3.12 full-test job for commit ``eebf809`` that replacement
left the controller and the surviving workers alive with no further
reports for the rest of the six-hour job limit.

Two bounds close that hole:

* A crashed worker is not replaced. The session records the node id and
  shuts down, so the failure names the test instead of scheduling it again.
  Replacing the worker is intentionally not re-enabled: on the Python 3.12
  full-test job for ``eebf809`` that replacement left the controller with
  no further reports until the job limit. The failure record is the exit
  file described below, not a second attempt.
* The controller keeps its own clock. The worker timer dumps stacks with
  ``faulthandler`` and exits without taking pytest's terminal lock, which
  the stock timer can block on. If reports still stop after that test's
  own timeout, the controller exits as well. A hang outside a test item,
  such as interpreter shutdown joining a non-daemon thread, uses the
  silence bound because no per-test timer is armed then.

Both exits write a JSON record before ``os._exit``. xdist's ``node down``
line does not include the worker stderr, so the record is the copy CI
uploads. It carries the node id, the stack, the elapsed time, and the
process RSS and CPU counters.

The record is best effort and the exit is not. Each exit path runs its
report inside ``try``/``finally`` around ``os._exit``, and the record
writers catch their own errors, so a full disk, an exhausted descriptor
table, or a bug in the report cannot leave a worker or the controller
running until the CI job limit. The record directory is resolved to an
absolute path when pytest configures, because tests may ``chdir``.
"""

from __future__ import annotations

import faulthandler
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

try:
    import resource
except ImportError:
    # ``resource`` is Unix-only. Windows still records the exit; it omits
    # the RSS and CPU counters that this module would have supplied.
    resource = None

_STATE_ENV = "MATTERVIS_PYTEST_STALL_DIR"
_SILENCE_ENV = "MATTERVIS_PYTEST_STALL_SILENCE"
_GRACE_ENV = "MATTERVIS_PYTEST_STALL_GRACE"
_COLLECTION_ENV = "MATTERVIS_PYTEST_STALL_COLLECTION"
_EXIT_ENV = "MATTERVIS_PYTEST_EXIT_DIR"
_DEFAULT_SILENCE = 90.0
_DEFAULT_GRACE = 30.0
_DEFAULT_COLLECTION = 180.0

_stop = threading.Event()
_lock = threading.Lock()
_last_progress = 0.0
_saw_test = False
_recent: list[str] = []
# Set in ``pytest_configure`` from the start directory. A test that
# changes directory must not move where the exit record lands.
_exit_directory: Path | None = None


def _seconds(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def _resolve_exit_dir() -> Path:
    """Absolute exit-record directory for the current working directory."""

    override = os.environ.get(_EXIT_ENV)
    path = Path(override) if override else Path("ci-diagnostics") / "worker-exits"
    return Path(os.path.abspath(path))


def _exit_dir() -> Path:
    path = _exit_directory if _exit_directory is not None else _resolve_exit_dir()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _max_rss_kb(raw: int, platform: str | None = None) -> int:
    """``ru_maxrss`` in kilobytes.

    getrusage(2) reports kilobytes on Linux and the BSDs and bytes on
    macOS.
    """

    platform = sys.platform if platform is None else platform
    value = int(raw)
    return value // 1024 if platform == "darwin" else value


def _current_rss_kb() -> int | None:
    """Current resident set from ``/proc/self/status``, else None.

    Platforms without that file report only the peak, which is
    ``max_rss_kb``; it is not relabelled as the current value.
    """

    try:
        text = Path("/proc/self/status").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        if line.startswith("VmRSS:"):
            try:
                return int(line.split()[1])
            except (IndexError, ValueError):
                return None
    return None


def _resource_metrics() -> dict[str, object]:
    if resource is None:
        return {
            "rss_kb": None,
            "max_rss_kb": None,
            "cpu_user_s": None,
            "cpu_system_s": None,
            "loadavg": None,
        }
    rss_kb = _current_rss_kb()
    usage = resource.getrusage(resource.RUSAGE_SELF)
    try:
        load = [round(value, 3) for value in os.getloadavg()]
    except (AttributeError, OSError):
        load = None
    return {
        "rss_kb": rss_kb,
        "max_rss_kb": _max_rss_kb(usage.ru_maxrss),
        "cpu_user_s": usage.ru_utime,
        "cpu_system_s": usage.ru_stime,
        "loadavg": load,
    }


def _safe_write(text: str) -> None:
    try:
        sys.stderr.write(text)
        sys.stderr.flush()
    except Exception:
        pass


def _capture_stack() -> str:
    """Every thread's stack as text. Never raises.

    The stack goes through a temporary file so it can also be stored in
    the exit record. When that file cannot be opened, the stack is
    dumped straight to stderr instead.
    """

    try:
        handle = tempfile.TemporaryFile(mode="w+", encoding="utf-8")
    except Exception as exc:
        reason = f"stack capture failed: {type(exc).__name__}: {exc}"
        try:
            faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
            return reason + " (stack written to stderr)\n"
        except Exception:
            return reason + "\n"
    try:
        faulthandler.dump_traceback(file=handle, all_threads=True)
        handle.seek(0)
        return handle.read()
    except Exception as exc:
        return f"stack capture failed: {type(exc).__name__}: {exc}\n"
    finally:
        try:
            handle.close()
        except Exception:
            pass


def _write_exit_record(
    *,
    kind: str,
    nodeid: str,
    timeout: float,
    started: float | None,
    stack: str,
) -> str | None:
    """Write one exit record and return its path, or None. Never raises."""

    try:
        now = time.time()
        payload: dict[str, object] = {
            "kind": kind,
            "nodeid": nodeid,
            "pid": os.getpid(),
            "timeout_s": timeout,
            "started_unix": started,
            "elapsed_s": None if started is None else max(0.0, now - started),
            "stack": stack,
        }
        try:
            payload.update(_resource_metrics())
        except Exception as exc:
            payload["metrics_error"] = f"{type(exc).__name__}: {exc}"
        slug = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in nodeid)[-120:]
        path = _exit_dir() / f"{kind}-{os.getpid()}-{slug or 'worker'}.json"
        text = json.dumps(payload, indent=2, default=str) + "\n"
        with path.open("w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        return str(path)
    except Exception:
        return None


def _started_from_state() -> tuple[str, float, float | None]:
    """Node id, timeout, and start time of the running test. Never raises."""

    try:
        payload = json.loads(_state_path().read_text(encoding="utf-8"))
        return (
            str(payload.get("nodeid") or ""),
            float(payload.get("timeout") or 0.0),
            float(payload["started"]),
        )
    except Exception:
        return "", 0.0, None


def _exit_after(code: int, report, *args, exit_process=os._exit) -> None:
    """Run ``report(*args)``, then ``os._exit(code)`` whatever it raised.

    ``exit_process`` exists so a test can observe the call without
    ending its own process.
    """

    try:
        report(*args)
    except BaseException as exc:  # the exit below is the contract, not the report
        _safe_write(f"\nworker guard report failed: {type(exc).__name__}: {exc}\n")
    finally:
        exit_process(code)


def _report_timeout(fallback_nodeid: str, timeout: float) -> None:
    nodeid, _limit, started = _started_from_state()
    if not nodeid:
        nodeid = fallback_nodeid
    elapsed = ""
    if started is not None:
        elapsed = f" elapsed={max(0.0, time.time() - started):.3f}s"
    # The line that names the test goes first; the stack and the record
    # can be slow or fail.
    _safe_write(f"\nTimeout (>{timeout:g}s) from worker guard: {nodeid}{elapsed}\n")
    stack = _capture_stack()
    record = _write_exit_record(
        kind="timeout",
        nodeid=nodeid,
        timeout=timeout,
        started=started,
        stack=stack,
    )
    if record:
        _safe_write(f"exit record: {record}\n")
    _safe_write(stack)


def _report_stall(recent: list[str]) -> None:
    lines = [
        "pytest stalled: the controller received no further test reports",
    ]
    if recent:
        lines.append("last tests:")
        lines.extend(f"  {nodeid}" for nodeid in recent)
    directory = os.environ.get(_STATE_ENV)
    if directory:
        try:
            paths = sorted(Path(directory).glob("worker-*.json"))
        except OSError:
            paths = []
        for path in paths:
            try:
                lines.append(path.read_text(encoding="utf-8").strip())
            except OSError:
                continue
    _safe_write("\n".join(lines) + "\n")
    stack = _capture_stack()
    record = _write_exit_record(
        kind="stall",
        nodeid=recent[-1] if recent else "",
        timeout=0.0,
        started=None,
        stack=stack,
    )
    if record:
        _safe_write(f"exit record: {record}\n")
    _safe_write(stack)


def _state_dir() -> Path:
    override = os.environ.get(_STATE_ENV)
    path = Path(override) if override else Path(tempfile.mkdtemp(prefix="mv-pytest-stall-"))
    if not override:
        os.environ[_STATE_ENV] = str(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _controller_state_dir() -> Path:
    """A nested pytest must not watch the parent run's worker files."""
    path = Path(tempfile.mkdtemp(prefix="mv-pytest-stall-"))
    os.environ[_STATE_ENV] = str(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _state_path() -> Path:
    return _state_dir() / f"worker-{os.getpid()}.json"


def _clear_state(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except PermissionError as exc:
        if getattr(exc, "winerror", None) != 32:
            raise
        # A concurrent controller read shares writes but can block deletion on
        # Windows. Invalidate the completed test without waiting on that reader.
        path.write_text("{}", encoding="utf-8")


def _item_timeout(item: pytest.Item) -> float:
    marker = item.get_closest_marker("timeout")
    if marker is not None and marker.args:
        try:
            value = float(marker.args[0])
        except (TypeError, ValueError):
            value = 0.0
        if value > 0:
            return value
    raw = item.config.getini("timeout")
    try:
        value = float(raw) if raw else 0.0
    except (TypeError, ValueError):
        value = 0.0
    return value if value > 0 else _seconds(_SILENCE_ENV, _DEFAULT_SILENCE)


def _controller(config: pytest.Config) -> bool:
    return not hasattr(config, "workerinput")


def _note(nodeid: str) -> None:
    global _last_progress, _saw_test
    with _lock:
        _last_progress = time.monotonic()
        _saw_test = True
        _recent.append(nodeid)
        del _recent[:-8]


def _deadline_from_disk(now: float) -> float | None:
    directory = os.environ.get(_STATE_ENV)
    if not directory:
        return None
    grace = _seconds(_GRACE_ENV, _DEFAULT_GRACE)
    latest: float | None = None
    for path in Path(directory).glob("worker-*.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            started = float(payload["started"])
            timeout = float(payload["timeout"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        # ``started`` is wall time. Compare against wall time, not the
        # monotonic clock used for controller silence.
        end = started + timeout + grace
        if latest is None or end > latest:
            latest = end
    if latest is None:
        return None
    return latest - now


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    global _exit_directory, _last_progress
    option = getattr(config, "option", None)
    if option is not None and getattr(option, "maxworkerrestart", None) is None:
        option.maxworkerrestart = "0"
    # Controller and workers both resolve before any test can chdir.
    _exit_directory = _resolve_exit_dir()
    if not _controller(config):
        return
    _controller_state_dir()
    with _lock:
        _last_progress = time.monotonic()
    thread = threading.Thread(target=_watch, name="mv-pytest-stall", daemon=True)
    thread.start()


def _watch() -> None:
    global _last_progress
    while not _stop.wait(0.5):
        now_mono = time.monotonic()
        now_wall = time.time()
        with _lock:
            last = _last_progress
            saw_test = _saw_test
            recent = list(_recent)
        try:
            disk_remaining = _deadline_from_disk(now_wall)
        except Exception:
            # Unreadable worker state falls back to the silence bound; it
            # must not end this thread and with it the controller's clock.
            disk_remaining = None
        if disk_remaining is not None and disk_remaining > 0:
            # The in-flight test is still inside its own timeout. That is
            # progress even when no newer test has started, so a slow test
            # does not look idle the moment its state file is removed.
            with _lock:
                _last_progress = now_mono
            continue
        if disk_remaining is None:
            silence = (
                _seconds(_COLLECTION_ENV, _DEFAULT_COLLECTION)
                if not saw_test
                else _seconds(_SILENCE_ENV, _DEFAULT_SILENCE)
            )
            if now_mono - last < silence:
                continue
        _exit_after(3, _report_stall, recent)


@pytest.hookimpl(tryfirst=True)
def pytest_timeout_set_timer(item: pytest.Item, settings: object) -> bool | None:
    method = getattr(settings, "method", None)
    timeout = getattr(settings, "timeout", None)
    if method != "thread" or not timeout or float(timeout) <= 0:
        return None
    done = threading.Event()
    nodeid = str(item.nodeid)
    limit = float(timeout)

    def fire() -> None:
        if done.is_set():
            return
        # Everything that can fail runs inside ``_exit_after``.
        _exit_after(1, _report_timeout, nodeid, limit)

    timer = threading.Timer(limit, fire)
    timer.daemon = True
    timer.name = f"mv-pytest-timeout {item.nodeid}"

    def cancel() -> None:
        done.set()
        timer.cancel()

    item.cancel_timeout = cancel  # type: ignore[attr-defined]
    timer.start()
    return True


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item: pytest.Item):
    payload = {
        "nodeid": item.nodeid,
        "timeout": _item_timeout(item),
        "started": time.time(),
    }
    path = _state_path()
    path.write_text(json.dumps(payload), encoding="utf-8")
    try:
        yield
    finally:
        _clear_state(path)


@pytest.hookimpl
def pytest_runtest_logstart(nodeid: str, location: object) -> None:
    _note(nodeid)


@pytest.hookimpl
def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    _stop.set()


def pytest_unconfigure(config: pytest.Config) -> None:
    _stop.set()
