"""A wedged xdist worker must name the test and exit.

The Python 3.12 full job stayed at 98% for six hours after one worker
reported ``Not properly terminated``. Replacing that worker left the
controller waiting. These children assert the two bounds: a timeout is
one failed test, and a hang after the test item still ends the process.
"""

from __future__ import annotations

import errno
import json
import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT / "tests"
# Loaded with ``-p guard_faults`` after the guard. Every report helper
# raises, so the only way the child ends is the guard's ``os._exit``.
_FAULTS = """
import _pytest_worker_guard as guard


def _fail(*_args, **_kwargs):
    raise RuntimeError("injected exit-report failure")


for _name in ("_started_from_state", "_capture_stack", "_write_exit_record", "_resource_metrics"):
    setattr(guard, _name, _fail)
"""


@contextmanager
def _process_tree(proc):
    """Stop the fixture's workers even when its controller deliberately exits first."""
    if os.name != "nt":
        try:
            yield
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait(timeout=5)
        return

    # A Windows process group only routes console events. A job remains
    # addressable after the pytest controller has exited and owns its descendants.
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    job = kernel.CreateJobObjectW(None, None)
    assigned = False
    try:
        if not job or not kernel.AssignProcessToJobObject(job, int(proc._handle)):
            raise ctypes.WinError(ctypes.get_last_error())
        assigned = True
        # Registration precedes xdist startup, so every child joins this job.
        proc.stdin.write(b"1")
        proc.stdin.close()
        yield
    finally:
        try:
            if assigned:
                if not kernel.TerminateJobObject(job, 1):
                    raise ctypes.WinError(ctypes.get_last_error())
            elif proc.poll() is None:
                proc.kill()
        finally:
            if job:
                kernel.CloseHandle(job)
            if not proc.stdin.closed:
                proc.stdin.close()
            proc.wait(timeout=5)


def _run(
    tmp_path: Path,
    body: str,
    *,
    extra_env: dict[str, str],
    timeout: float,
    per_test_timeout: str = "1",
    plugins: tuple[str, ...] = (),
    files: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    suite = tmp_path / "suite"
    suite.mkdir()
    (suite / "test_guard_sample.py").write_text(textwrap.dedent(body), encoding="utf-8")
    for name, text in (files or {}).items():
        (suite / name).write_text(textwrap.dedent(text), encoding="utf-8")
    (suite / "pytest.ini").write_text(
        textwrap.dedent(
            f"""
            [pytest]
            timeout = {per_test_timeout}
            timeout_method = thread
            filterwarnings =
                ignore::pytest.PytestRemovedIn10Warning
            """
        ),
        encoding="utf-8",
    )
    env = os.environ.copy()
    # The suite directory carries any extra ``-p`` plugin modules.
    env["PYTHONPATH"] = os.pathsep.join([str(GUARD), str(suite), env.get("PYTHONPATH", "")])
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("PYTEST_ADDOPTS", None)
    env.pop("PYTEST_PLUGINS", None)
    env.update(extra_env)
    entry = ["-m", "pytest"]
    if os.name == "nt":
        entry = ["-c", textwrap.dedent("""
            import runpy
            import sys
            if sys.stdin.buffer.read(1) != b"1":
                sys.exit(1)
            runpy.run_module("pytest", run_name="__main__", alter_sys=True)
        """)]
    extra_plugins = [arg for name in plugins for arg in ("-p", name)]
    stdout = tmp_path / "pytest.stdout"
    stderr = tmp_path / "pytest.stderr"
    started = time.monotonic()
    # Listen for the controller's exit directly. A stuck worker can inherit an
    # output pipe, keeping communicate() blocked even after that exit.
    with stdout.open("wb") as out_stream, stderr.open("wb") as err_stream:
        proc = subprocess.Popen(
            [sys.executable, *entry, "-p", "xdist.plugin", "-p", "pytest_timeout",
             "-p", "_pytest_worker_guard", *extra_plugins, "-p", "no:cacheprovider",
             "-n", "2", "--dist", "loadfile", "--noconftest", "-q", str(suite / "test_guard_sample.py")],
            cwd=suite, env=env, stdout=out_stream, stderr=err_stream,
            stdin=subprocess.PIPE if os.name == "nt" else None,
            start_new_session=os.name != "nt",
        )
        with _process_tree(proc):
            proc.wait(timeout=timeout)
    out = stdout.read_text(encoding="utf-8")
    err = stderr.read_text(encoding="utf-8")
    elapsed = time.monotonic() - started
    return subprocess.CompletedProcess(proc.args, proc.returncode, out, err + f"\nELAPSED {elapsed:.2f}\n")


@pytest.mark.skipif(os.name != "nt", reason="Windows file sharing")
def test_finished_worker_marker_remains_idle_while_controller_read_is_open(tmp_path, monkeypatch):
    import _pytest_worker_guard as guard

    monkeypatch.setenv(guard._STATE_ENV, str(tmp_path))
    marker = guard._state_path()
    marker.write_text('{"started": 1, "timeout": 5}', encoding="utf-8")
    with marker.open(encoding="utf-8"):
        guard._clear_state(marker)
        assert guard._deadline_from_disk(2.0) is None
    guard._clear_state(marker)
    assert not marker.exists()


def test_timeout_names_the_test_and_does_not_replace_the_worker(tmp_path: Path):
    exit_dir = tmp_path / "exits"
    completed = _run(
        tmp_path,
        """
        import time

        def test_passes():
            assert True

        def test_sleeps_past_the_timeout():
            time.sleep(30)
        """,
        extra_env={"MATTERVIS_PYTEST_EXIT_DIR": str(exit_dir)},
        timeout=20,
    )
    report = completed.stdout + completed.stderr
    assert "test_sleeps_past_the_timeout" in report
    assert "replacing crashed worker" not in report
    assert completed.returncode != 0
    elapsed = float(report.rsplit("ELAPSED ", 1)[1].split()[0])
    assert elapsed < 15
    records = list(exit_dir.glob("timeout-*.json"))
    assert records, report
    payload = json.loads(records[0].read_text(encoding="utf-8"))
    assert payload["kind"] == "timeout"
    assert "test_sleeps_past_the_timeout" in payload["nodeid"]
    assert payload["elapsed_s"] >= 1
    assert payload["stack"]
    if payload["max_rss_kb"] is None:
        # No ``resource`` module (Windows): no counters at all.
        assert payload["rss_kb"] is None
        assert payload["cpu_user_s"] is None
    else:
        assert payload["max_rss_kb"] > 0
        assert payload["cpu_user_s"] is not None
        # Only ``/proc`` gives the current resident set; elsewhere it is None.
        assert payload["rss_kb"] is None or payload["rss_kb"] > 0


def test_timeout_exits_even_when_every_report_helper_raises(tmp_path: Path):
    """A failing stack dump or record write must not skip ``os._exit``.

    Without the exit in ``finally`` the timer thread dies with the
    exception, the test sleeps on, and this child outlives its bound.
    """
    exit_dir = tmp_path / "exits"
    completed = _run(
        tmp_path,
        """
        import time

        def test_sleeps_past_the_timeout():
            time.sleep(30)
        """,
        extra_env={"MATTERVIS_PYTEST_EXIT_DIR": str(exit_dir)},
        timeout=20,
        plugins=("guard_faults",),
        files={"guard_faults.py": _FAULTS},
    )
    report = completed.stdout + completed.stderr
    assert completed.returncode != 0, report
    assert "test_sleeps_past_the_timeout" in report
    assert "replacing crashed worker" not in report
    elapsed = float(report.rsplit("ELAPSED ", 1)[1].split()[0])
    assert elapsed < 15, report
    assert not list(exit_dir.glob("*.json")), report


def test_controller_exits_even_when_the_stall_report_raises(tmp_path: Path):
    completed = _run(
        tmp_path,
        """
        import time

        def test_blocks_without_a_timer():
            time.sleep(300)
        """,
        extra_env={
            "MATTERVIS_PYTEST_STALL_SILENCE": "3",
            "MATTERVIS_PYTEST_STALL_COLLECTION": "30",
            "MATTERVIS_PYTEST_STALL_GRACE": "2",
        },
        timeout=25,
        per_test_timeout="0",
        plugins=("guard_faults",),
        files={"guard_faults.py": _FAULTS},
    )
    report = completed.stdout + completed.stderr
    assert "pytest stalled" in report
    assert "worker guard report failed: RuntimeError" in report
    assert completed.returncode != 0
    elapsed = float(report.rsplit("ELAPSED ", 1)[1].split()[0])
    assert elapsed < 20, report


def test_exit_after_calls_the_exit_whatever_the_report_raises():
    import _pytest_worker_guard as guard

    exits: list[int] = []

    def disk_full() -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    def interrupted() -> None:
        raise KeyboardInterrupt

    guard._exit_after(1, disk_full, exit_process=exits.append)
    guard._exit_after(3, interrupted, exit_process=exits.append)
    guard._exit_after(5, lambda: None, exit_process=exits.append)
    assert exits == [1, 3, 5]


def test_exit_record_helpers_never_raise(tmp_path: Path, monkeypatch):
    import _pytest_worker_guard as guard

    def out_of_descriptors(*_args, **_kwargs):
        raise OSError(errno.EMFILE, "Too many open files")

    monkeypatch.setattr(
        guard,
        "tempfile",
        SimpleNamespace(TemporaryFile=out_of_descriptors, mkdtemp=tempfile.mkdtemp),
    )
    stack = guard._capture_stack()
    assert stack.startswith("stack capture failed: OSError")

    monkeypatch.setattr(guard, "_exit_directory", tmp_path / "exits")
    monkeypatch.setattr(guard, "_resource_metrics", out_of_descriptors)
    written = guard._write_exit_record(
        kind="timeout", nodeid="tests/x.py::test_y", timeout=1.0, started=None, stack=stack
    )
    assert written is not None
    payload = json.loads(Path(written).read_text(encoding="utf-8"))
    assert payload["metrics_error"].startswith("OSError")
    assert payload["nodeid"] == "tests/x.py::test_y"

    monkeypatch.setattr(guard, "_exit_dir", out_of_descriptors)
    assert guard._write_exit_record(
        kind="timeout", nodeid="tests/x.py::test_y", timeout=1.0, started=None, stack=stack
    ) is None

    monkeypatch.setattr(guard, "_state_path", out_of_descriptors)
    assert guard._started_from_state() == ("", 0.0, None)


def test_exit_record_directory_is_fixed_before_a_test_changes_directory(tmp_path: Path, monkeypatch):
    import _pytest_worker_guard as guard

    start = tmp_path / "start"
    elsewhere = tmp_path / "elsewhere"
    start.mkdir()
    elsewhere.mkdir()
    monkeypatch.setattr(guard, "_exit_directory", None)
    monkeypatch.setenv(guard._EXIT_ENV, "relative-exits")
    monkeypatch.chdir(start)
    # A worker config: ``pytest_configure`` resolves the directory and
    # returns before the controller-only stall thread.
    worker = SimpleNamespace(option=SimpleNamespace(maxworkerrestart="0"), workerinput={})
    guard.pytest_configure(worker)
    monkeypatch.chdir(elsewhere)
    written = guard._write_exit_record(
        kind="timeout", nodeid="tests/x.py::test_y", timeout=1.0, started=None, stack="stack"
    )
    assert written is not None
    assert Path(written).parent.resolve() == (start / "relative-exits").resolve()
    assert not (elsewhere / "relative-exits").exists()


def test_peak_rss_is_reported_in_kilobytes_on_every_platform():
    import _pytest_worker_guard as guard

    # getrusage(2): bytes on macOS, kilobytes on Linux and the BSDs.
    assert guard._max_rss_kb(2048 * 1024, "darwin") == 2048
    assert guard._max_rss_kb(2048, "linux") == 2048
    assert guard._max_rss_kb(2048, "freebsd14") == 2048


def test_slow_test_inside_its_timeout_is_not_a_stall(tmp_path: Path):
    """A passing test longer than the silence bound must not fail the run.

    The state file is removed when the test ends. Silence is measured from
    the last moment that file was still inside its timeout, not from the
    moment the test started.
    """
    completed = _run(
        tmp_path,
        """
        import time

        def test_runs_longer_than_silence():
            time.sleep(6)
        """,
        extra_env={
            "MATTERVIS_PYTEST_STALL_SILENCE": "2",
            "MATTERVIS_PYTEST_STALL_COLLECTION": "30",
            "MATTERVIS_PYTEST_STALL_GRACE": "30",
        },
        timeout=20,
        per_test_timeout="30",
    )
    report = completed.stdout + completed.stderr
    assert "pytest stalled" not in report
    assert completed.returncode == 0, report
    elapsed = float(report.rsplit("ELAPSED ", 1)[1].split()[0])
    assert elapsed < 18


def test_controller_exits_when_reports_stop_inside_a_test(tmp_path: Path):
    """A test with no timer still ends the controller.

    ``timeout = 0`` leaves the per-test timer unarmed, which is the same
    shape as a hang after the timer has already been cancelled. The
    controller's silence bound is what ends that process.
    """
    completed = _run(
        tmp_path,
        """
        import time

        def test_blocks_without_a_timer():
            time.sleep(300)
        """,
        extra_env={
            "MATTERVIS_PYTEST_STALL_SILENCE": "3",
            "MATTERVIS_PYTEST_STALL_COLLECTION": "30",
            "MATTERVIS_PYTEST_STALL_GRACE": "2",
        },
        timeout=25,
        per_test_timeout="0",
    )
    report = completed.stdout + completed.stderr
    assert "pytest stalled" in report
    assert "test_blocks_without_a_timer" in report
    assert completed.returncode != 0
    elapsed = float(report.rsplit("ELAPSED ", 1)[1].split()[0])
    assert elapsed < 20
