"""Config loads lazily, migrates the legacy file once, and stays inside one process.

Per-user paths come from the ``user_dirs`` fixture, which patches the
path functions. ``platformdirs`` ignores ``XDG_*`` on macOS and Windows,
so environment variables alone would reach the real user directories.
"""

from __future__ import annotations

import os
from pathlib import Path
import queue
import subprocess
import sys
import threading

import pytest

import mat_viewer.distribution.paths as paths
from mat_viewer.config import (
    CONFIG_CROSS_PROCESS_LIMIT,
    CONFIG_RELOAD_SCOPE,
    current_config,
    reload_config,
)
from mat_viewer.config.loader import delete_user_config, load_config
from mat_viewer.config.schema import BUILTIN_STYLE


REPO = Path(__file__).resolve().parents[2]
BUILTIN_ATOM_SCALE = BUILTIN_STYLE["atom_scale"]


def _write_legacy(user_dirs, text: str) -> Path:
    legacy = user_dirs.legacy
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text(text, encoding="utf-8")
    return legacy


def _marker_status() -> str | None:
    recorded = paths.read_migration_marker(paths.config_migration_marker())
    return None if recorded is None else recorded.get("status")


def test_reload_scope_is_the_calling_process() -> None:
    assert CONFIG_RELOAD_SCOPE == "process"
    assert "in-process" in CONFIG_CROSS_PROCESS_LIMIT
    assert "no file watcher" in CONFIG_CROSS_PROCESS_LIMIT
    assert "Two operating-system users" in CONFIG_CROSS_PROCESS_LIMIT


def test_import_does_not_read_the_user_file(tmp_path) -> None:
    marker = tmp_path / "config.toml"
    marker.write_text("[style]\natom_scale = 9.5\n", encoding="utf-8")
    env = os.environ.copy()
    env["ATOMAESTRO_CONFIG"] = str(marker)
    env["PYTHONPATH"] = str(REPO)
    env["PYTHONUNBUFFERED"] = "1"
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            "import mat_viewer.config as config\n"
            "assert config._CURRENT_CONFIG is None\n"
            "print('lazy-ok')\n",
        ],
        env=env,
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "lazy-ok"


def test_legacy_config_is_copied_and_kept(user_dirs) -> None:
    legacy = _write_legacy(user_dirs, "[style]\natom_scale = 1.7\n")

    loaded = load_config()

    assert loaded.style.get("atom_scale") == 1.7
    assert user_dirs.config.read_text(encoding="utf-8") == legacy.read_text(encoding="utf-8")
    assert legacy.read_text(encoding="utf-8") == "[style]\natom_scale = 1.7\n"
    assert _marker_status() == "copied"
    assert paths.config_migration_marker().parent == user_dirs.data / paths.MIGRATION_DIRNAME


def test_existing_platform_config_is_not_replaced(user_dirs) -> None:
    legacy = _write_legacy(user_dirs, "[style]\natom_scale = 1.7\n")
    user_dirs.config.parent.mkdir(parents=True)
    user_dirs.config.write_text("[style]\natom_scale = 1.1\n", encoding="utf-8")

    assert load_config().style.get("atom_scale") == 1.1
    assert legacy.read_text(encoding="utf-8").endswith("1.7\n")
    assert _marker_status() == "kept-existing"


def test_reset_does_not_bring_back_the_legacy_config(user_dirs) -> None:
    legacy = _write_legacy(user_dirs, "[style]\natom_scale = 1.7\n")
    assert load_config().style.get("atom_scale") == 1.7
    assert user_dirs.config.is_file()

    # ``DELETE /api/v2/config`` calls exactly these two functions.
    from mat_viewer import config as config_mod

    previous = config_mod._CURRENT_CONFIG
    try:
        assert delete_user_config() is True
        assert reload_config().style.get("atom_scale") == BUILTIN_ATOM_SCALE
    finally:
        config_mod._CURRENT_CONFIG = previous

    # A later load, in this process or a new one, neither copies nor reads
    # the legacy file again.
    for _ in range(2):
        assert load_config().style.get("atom_scale") == BUILTIN_ATOM_SCALE
    assert not user_dirs.config.exists()
    assert legacy.read_text(encoding="utf-8") == "[style]\natom_scale = 1.7\n"
    assert _marker_status() == "copied"


def test_reset_before_the_first_load_also_holds(user_dirs) -> None:
    _write_legacy(user_dirs, "[style]\natom_scale = 1.7\n")

    assert delete_user_config() is False

    assert _marker_status() == "abandoned"
    assert load_config().style.get("atom_scale") == BUILTIN_ATOM_SCALE
    assert not user_dirs.config.exists()


def test_failed_config_copy_reads_the_legacy_file_and_retries(user_dirs, monkeypatch) -> None:
    legacy = _write_legacy(user_dirs, "[style]\natom_scale = 1.4\n")
    real_create = paths._create_exclusive

    def refuse(payload: bytes, dest: Path) -> bool:
        raise OSError("config directory is not writable")

    monkeypatch.setattr(paths, "_create_exclusive", refuse)
    loaded = load_config()

    assert loaded.style.get("atom_scale") == 1.4
    assert not user_dirs.config.exists()
    assert legacy.is_file()
    assert _marker_status() is None

    monkeypatch.setattr(paths, "_create_exclusive", real_create)
    assert load_config().style.get("atom_scale") == 1.4
    assert user_dirs.config.read_text(encoding="utf-8") == "[style]\natom_scale = 1.4\n"
    assert _marker_status() == "copied"


def test_symlinked_legacy_config_copies_the_target(tmp_path, user_dirs) -> None:
    dotfiles = tmp_path / "dotfiles" / "atomaestro.toml"
    dotfiles.parent.mkdir()
    dotfiles.write_text("[style]\natom_scale = 1.9\n", encoding="utf-8")
    legacy = user_dirs.legacy
    legacy.parent.mkdir(parents=True)
    try:
        legacy.symlink_to(dotfiles)
    except OSError:
        pytest.skip("symlinks are not available")

    assert load_config().style.get("atom_scale") == 1.9

    copied = user_dirs.config
    assert copied.is_file()
    assert not copied.is_symlink()
    assert copied.read_text(encoding="utf-8") == "[style]\natom_scale = 1.9\n"
    assert legacy.is_symlink()
    assert dotfiles.read_text(encoding="utf-8") == "[style]\natom_scale = 1.9\n"


def test_explicit_config_variable_skips_the_migration(tmp_path, user_dirs, monkeypatch) -> None:
    _write_legacy(user_dirs, "[style]\natom_scale = 1.7\n")
    explicit = tmp_path / "explicit.toml"
    explicit.write_text("[style]\natom_scale = 1.3\n", encoding="utf-8")
    monkeypatch.setenv("ATOMAESTRO_CONFIG", str(explicit))

    assert load_config().style.get("atom_scale") == 1.3
    assert not user_dirs.config.exists()
    assert not user_dirs.data.exists()


def _line_reader(stream) -> "queue.Queue[str]":
    """Read ``stream`` on a thread; ``select`` does not accept pipes on Windows."""

    lines: queue.Queue[str] = queue.Queue()

    def pump() -> None:
        for line in stream:
            lines.put(line)
        lines.put("")

    threading.Thread(target=pump, daemon=True).start()
    return lines


def test_reload_does_not_cross_processes(tmp_path) -> None:
    path = tmp_path / "config.toml"
    path.write_text("[style]\natom_scale = 1.5\n", encoding="utf-8")
    script = """
from mat_viewer.config import current_config, reload_config
print(current_config().style.get("atom_scale"), flush=True)
input()
print(current_config().style.get("atom_scale"), flush=True)
input()
reload_config()
print(current_config().style.get("atom_scale"), flush=True)
"""
    env = os.environ.copy()
    env["ATOMAESTRO_CONFIG"] = str(path)
    env["PYTHONPATH"] = str(REPO)
    env["PYTHONUNBUFFERED"] = "1"
    from mat_viewer import config as config_mod

    previous = config_mod._CURRENT_CONFIG
    with subprocess.Popen(
        [sys.executable, "-c", script],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as proc:
        assert proc.stdout is not None
        lines = _line_reader(proc.stdout)

        def read_line() -> str:
            try:
                line = lines.get(timeout=20)
            except queue.Empty:
                raise AssertionError("child produced no output within 20 s") from None
            if not line:
                proc.wait(timeout=10)
                err = proc.stderr.read() if proc.stderr is not None else ""
                raise AssertionError(f"child exited early: {err}")
            return line.strip()

        try:
            first = read_line()
            assert first == "1.5"
            path.write_text("[style]\natom_scale = 2.5\n", encoding="utf-8")
            reload_config(str(path))
            assert current_config().style.get("atom_scale") == 2.5
            assert proc.stdin is not None
            proc.stdin.write("\n")
            proc.stdin.flush()
            second = read_line()
            proc.stdin.write("\n")
            proc.stdin.flush()
            third = read_line()
            assert second == "1.5"
            assert third == "2.5"
        finally:
            config_mod._CURRENT_CONFIG = previous
            if proc.poll() is None:
                proc.kill()
    fresh = subprocess.run(
        [
            sys.executable,
            "-c",
            "from mat_viewer.config import current_config\n"
            "print(current_config().style.get('atom_scale'))\n",
        ],
        env=env,
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert fresh.returncode == 0, fresh.stderr
    assert fresh.stdout.strip() == "2.5"
