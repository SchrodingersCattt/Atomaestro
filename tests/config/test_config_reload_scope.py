"""Config loads lazily, migrates the legacy file, and stays inside one process."""

from __future__ import annotations

import os
from pathlib import Path
import select
import subprocess
import sys

import pytest

from mat_viewer.config import (
    CONFIG_CROSS_PROCESS_LIMIT,
    CONFIG_RELOAD_SCOPE,
    current_config,
    reload_config,
)
from mat_viewer.config.loader import load_config


REPO = Path(__file__).resolve().parents[2]


def _isolate_home(monkeypatch, home: Path) -> None:
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local" / "share"))
    monkeypatch.delenv("ATOMAESTRO_CONFIG", raising=False)
    monkeypatch.delenv("MATTERVIS_CONFIG", raising=False)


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


def test_legacy_config_is_copied_and_kept(tmp_path, monkeypatch) -> None:
    home = tmp_path / "home"
    _isolate_home(monkeypatch, home)
    legacy = home / ".config" / "mattervis" / "config.toml"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("[style]\natom_scale = 1.7\n", encoding="utf-8")

    loaded = load_config()

    copied = home / ".config" / "atomaestro" / "config.toml"
    assert loaded.style.get("atom_scale") == 1.7
    assert copied.read_text(encoding="utf-8") == legacy.read_text(encoding="utf-8")
    assert legacy.read_text(encoding="utf-8") == "[style]\natom_scale = 1.7\n"


def test_existing_platform_config_is_not_replaced(tmp_path, monkeypatch) -> None:
    home = tmp_path / "home"
    _isolate_home(monkeypatch, home)
    legacy = home / ".config" / "mattervis" / "config.toml"
    current = home / ".config" / "atomaestro" / "config.toml"
    legacy.parent.mkdir(parents=True)
    current.parent.mkdir(parents=True)
    legacy.write_text("[style]\natom_scale = 1.7\n", encoding="utf-8")
    current.write_text("[style]\natom_scale = 1.1\n", encoding="utf-8")

    assert load_config().style.get("atom_scale") == 1.1
    assert legacy.read_text(encoding="utf-8").endswith("1.7\n")


def test_failed_config_copy_falls_back_to_the_legacy_file(tmp_path, monkeypatch) -> None:
    home = tmp_path / "home"
    _isolate_home(monkeypatch, home)
    legacy = home / ".config" / "mattervis" / "config.toml"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("[style]\natom_scale = 1.4\n", encoding="utf-8")
    real_write = Path.write_bytes

    def refuse(self: Path, data: bytes) -> int:
        if self.name.endswith(".migrate-tmp"):
            raise OSError("config directory is not writable")
        return real_write(self, data)

    monkeypatch.setattr(Path, "write_bytes", refuse)
    loaded = load_config()
    assert loaded.style.get("atom_scale") == 1.4
    assert not (home / ".config" / "atomaestro" / "config.toml").exists()
    assert legacy.is_file()


def test_escaped_config_symlink_is_not_copied(tmp_path, monkeypatch) -> None:
    home = tmp_path / "home"
    _isolate_home(monkeypatch, home)
    secret = tmp_path / "secret.toml"
    secret.write_text("[style]\natom_scale = 9\n", encoding="utf-8")
    legacy = home / ".config" / "mattervis" / "config.toml"
    legacy.parent.mkdir(parents=True)
    try:
        legacy.symlink_to(secret)
    except OSError:
        pytest.skip("symlinks are not available")

    assert load_config().style.get("atom_scale") == 1.0
    assert not (home / ".config" / "atomaestro" / "config.toml").exists()
    assert secret.read_text(encoding="utf-8") == "[style]\natom_scale = 9\n"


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

        def read_line() -> str:
            assert proc.stdout is not None
            ready, _, _ = select.select([proc.stdout], [], [], 20)
            if not ready:
                err = proc.stderr.read() if proc.stderr is not None else ""
                raise AssertionError(f"child produced no output: {err}")
            return proc.stdout.readline().strip()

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
