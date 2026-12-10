"""Install state stays out of site-packages and the wheel example loads."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

import pytest

from mat_viewer.distribution.examples import BUNDLED_EXAMPLE_KEY, bundled_example_path
from mat_viewer.distribution.paths import (
    PRESET_FILENAME,
    STATE_DIRNAME,
    user_data_root,
)
from mat_viewer.presets import (
    LOCAL_STATE_DIRNAME,
    default_preset_path,
    get_default_catalog,
    save_preset,
    workspace_root,
)
from mat_viewer.scenes import SceneStore


REPO = Path(__file__).resolve().parents[2]


def _snapshot(root: Path) -> list[tuple[str, bytes | None]]:
    rows: list[tuple[str, bytes | None]] = []
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            rows.append((relative, None))
        elif path.is_file():
            rows.append((relative, path.read_bytes()))
    return rows


def test_state_dirname_matches_the_preset_constant() -> None:
    assert STATE_DIRNAME == LOCAL_STATE_DIRNAME
    assert PRESET_FILENAME == "crystal_view_preset.json"


def test_checkout_workspace_stays_the_repository() -> None:
    package = REPO / "mat_viewer"
    root = Path(workspace_root(str(package)))
    assert root == REPO
    assert "site-packages" not in root.parts
    assert "dist-packages" not in root.parts


def test_site_packages_redirects_and_does_not_write(tmp_path, monkeypatch) -> None:
    site = tmp_path / "site-packages"
    local = site / ".local"
    local.mkdir(parents=True)
    preset = local / "crystal_view_preset.json"
    preset.write_text('{"version": 1, "marker": "legacy"}\n', encoding="utf-8")
    (site / "mat_viewer").mkdir()
    package_local = site / "mat_viewer" / ".local"
    package_local.mkdir()
    (package_local / "note.txt").write_text("kept\n", encoding="utf-8")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    before = _snapshot(site)

    root = workspace_root(str(site / "mat_viewer"))

    assert _snapshot(site) == before
    assert "site-packages" not in Path(root).parts
    copied = Path(root) / ".local" / "crystal_view_preset.json"
    assert copied.read_text(encoding="utf-8") == preset.read_text(encoding="utf-8")
    assert (Path(root) / ".local" / "note.txt").read_text(encoding="utf-8") == "kept\n"
    assert preset.read_text(encoding="utf-8").startswith('{"version": 1')


def test_existing_user_file_is_not_replaced(tmp_path, monkeypatch) -> None:
    site = tmp_path / "site-packages"
    local = site / ".local"
    local.mkdir(parents=True)
    (local / "crystal_view_preset.json").write_text("OLD", encoding="utf-8")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    user_preset = user_data_root() / ".local" / "crystal_view_preset.json"
    user_preset.parent.mkdir(parents=True)
    user_preset.write_text("NEW", encoding="utf-8")

    workspace_root(str(site / "mat_viewer"))

    assert user_preset.read_text(encoding="utf-8") == "NEW"
    assert (local / "crystal_view_preset.json").read_text(encoding="utf-8") == "OLD"


def test_migration_skips_symlinks(tmp_path, monkeypatch) -> None:
    site = tmp_path / "site-packages"
    local = site / ".local"
    local.mkdir(parents=True)
    (local / "real.json").write_text("real", encoding="utf-8")
    secret = tmp_path / "secret.txt"
    secret.write_text("secret-bytes", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "note.txt").write_text("nope", encoding="utf-8")
    try:
        (local / "linked.json").symlink_to(secret)
        (local / "escape").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are not available")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))

    root = Path(workspace_root(str(site / "mat_viewer")))

    assert (root / ".local" / "real.json").read_text(encoding="utf-8") == "real"
    assert not (root / ".local" / "linked.json").exists()
    assert not (root / ".local" / "escape").exists()
    assert secret.read_text(encoding="utf-8") == "secret-bytes"
    assert (local / "linked.json").is_symlink()


def test_failed_copy_still_reads_legacy_and_refuses_to_write_it(tmp_path, monkeypatch) -> None:
    site = tmp_path / "site-packages"
    local = site / ".local"
    local.mkdir(parents=True)
    preset = local / "crystal_view_preset.json"
    preset.write_text('{"version": 1, "marker": "legacy"}', encoding="utf-8")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    import mat_viewer.distribution.paths as paths

    monkeypatch.setattr(paths, "installed_container_of_this_package", lambda: site)
    real_write = Path.write_bytes

    def refuse_migration_write(self: Path, data: bytes) -> int:
        if self.name.endswith(".migrate-tmp"):
            raise OSError("destination refused the copy")
        return real_write(self, data)

    monkeypatch.setattr(Path, "write_bytes", refuse_migration_write)
    try:
        root = workspace_root(str(site / "mat_viewer"))
    finally:
        monkeypatch.setattr(Path, "write_bytes", real_write)
    legacy = default_preset_path(root)

    assert Path(legacy) == preset
    assert preset.read_text(encoding="utf-8") == '{"version": 1, "marker": "legacy"}'
    with pytest.raises(OSError, match="read-only"):
        save_preset(legacy, {"version": 1, "marker": "changed"})
    assert preset.read_text(encoding="utf-8") == '{"version": 1, "marker": "legacy"}'
    assert not (site / ".local" / "crystal_view_preset.json.migrate-tmp").exists()


def test_save_preset_and_scene_store_refuse_install_tree(tmp_path) -> None:
    site = tmp_path / "site-packages"
    target = site / ".local" / "crystal_view_preset.json"
    before = target.exists()
    with pytest.raises(OSError, match="read-only"):
        save_preset(str(target), {"version": 1})
    assert target.exists() is before
    store = SceneStore(str(site / ".local" / "crystal_view_scenes.json"))
    with pytest.raises(OSError, match="read-only"):
        store.write_payload({"version": 1, "scenes": []})
    assert not (site / ".local").exists()


def test_two_users_do_not_share_presets(tmp_path) -> None:
    site = tmp_path / "site-packages" / "mat_viewer"
    site.mkdir(parents=True)
    script = """
import os
from pathlib import Path
from mat_viewer.presets import default_preset_path, load_preset, save_preset, workspace_root
root = workspace_root(os.environ["SITE"])
path = default_preset_path(root)
print(root)
if os.environ["MODE"] == "write":
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    save_preset(path, {"version": 1, "owner": os.environ["OWNER"]})
    print("wrote")
else:
    print("exists" if os.path.isfile(path) else "missing")
    if os.path.isfile(path):
        print(load_preset(path).get("owner"))
"""

    def run(owner: str, mode: str) -> subprocess.CompletedProcess[str]:
        home = tmp_path / owner
        env = os.environ.copy()
        env.update(
            {
                "HOME": str(home),
                "USERPROFILE": str(home),
                "XDG_DATA_HOME": str(home / "data"),
                "XDG_CONFIG_HOME": str(home / "config"),
                "LOCALAPPDATA": str(home / "local"),
                "SITE": str(site),
                "MODE": mode,
                "OWNER": owner,
                "PYTHONPATH": str(REPO),
                "PYTHONUNBUFFERED": "1",
            }
        )
        return subprocess.run(
            [sys.executable, "-c", script],
            env=env,
            text=True,
            capture_output=True,
            check=False,
            timeout=60,
        )

    wrote = run("user-one", "write")
    assert wrote.returncode == 0, wrote.stderr
    other = run("user-two", "read")
    assert other.returncode == 0, other.stderr
    assert other.stdout.splitlines()[-1] == "missing"
    assert run("user-one", "read").stdout.splitlines()[-1] == "user-one"


def test_default_catalog_uses_the_packaged_example(tmp_path, monkeypatch) -> None:
    site = tmp_path / "site-packages" / "mat_viewer"
    site.mkdir(parents=True)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    root = workspace_root(str(site))
    catalog = get_default_catalog(root_dir=root)
    assert BUNDLED_EXAMPLE_KEY in catalog
    cif_path = Path(catalog[BUNDLED_EXAMPLE_KEY]["cif_path"])
    assert cif_path.is_file()
    assert "site-packages" not in cif_path.parts
    assert cif_path == Path(bundled_example_path())
    isolated = get_default_catalog(root_dir=str(tmp_path / "scratch"))
    assert BUNDLED_EXAMPLE_KEY not in isolated


def test_checkout_catalog_keeps_dap4_and_adds_the_example() -> None:
    catalog = get_default_catalog(root_dir=str(REPO))
    assert "DAP-4" in catalog
    assert BUNDLED_EXAMPLE_KEY in catalog
    assert Path(catalog[BUNDLED_EXAMPLE_KEY]["cif_path"]).is_file()


def test_bundled_example_parses() -> None:
    from mat_viewer.structure.cif_parse import load_cif

    parsed = load_cif(bundled_example_path())
    assert len(parsed.atoms) == 8
    symbols = {atom["elem"] for atom in parsed.atoms}
    assert symbols == {"Na", "Cl"}
