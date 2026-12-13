"""Install state stays out of site-packages and the wheel example loads.

Every test that touches a per-user location uses the ``user_dirs``
fixture, which replaces the path functions rather than ``XDG_*``
variables, so no run writes into a real user directory.
"""

from __future__ import annotations

import errno
import os
from pathlib import Path
import subprocess
import sys

import pytest

import mat_viewer.distribution.examples as examples
import mat_viewer.distribution.paths as paths
from mat_viewer.distribution.examples import BUNDLED_EXAMPLE_KEY, bundled_example_path
from mat_viewer.distribution.paths import (
    PRESET_FILENAME,
    STATE_DIRNAME,
    fallback_catalog_roots,
    install_migration_marker,
    read_migration_marker,
)
from mat_viewer.presets import (
    LOCAL_STATE_DIRNAME,
    default_preset_path,
    get_default_catalog,
    load_preset,
    preset_read_path,
    save_preset,
    workspace_root,
)
from mat_viewer.presets import core as presets_core
from mat_viewer.scenes import SceneStore


REPO = Path(__file__).resolve().parents[2]
LEGACY_PRESET = '{"version": 1, "marker": "legacy"}'


def _snapshot(root: Path) -> list[tuple[str, bytes | None]]:
    rows: list[tuple[str, bytes | None]] = []
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            rows.append((relative, None))
        elif path.is_file():
            rows.append((relative, path.read_bytes()))
    return rows


def _site_with_legacy_state(tmp_path: Path) -> Path:
    site = tmp_path / "site-packages"
    local = site / STATE_DIRNAME
    local.mkdir(parents=True)
    (local / PRESET_FILENAME).write_text(LEGACY_PRESET, encoding="utf-8")
    (local / "crystal_view_scenes.json").write_text('{"scenes": []}', encoding="utf-8")
    package_local = site / "mat_viewer" / STATE_DIRNAME
    package_local.mkdir(parents=True)
    (package_local / "note.txt").write_text("kept\n", encoding="utf-8")
    return site


def _new_process(monkeypatch) -> None:
    """Forget the in-process memo; only the persistent marker remains."""

    monkeypatch.setattr(paths, "_PREPARED", set())


def test_state_dirname_matches_the_preset_constant() -> None:
    assert STATE_DIRNAME == LOCAL_STATE_DIRNAME
    assert PRESET_FILENAME == "crystal_view_preset.json"


def test_checkout_workspace_stays_the_repository() -> None:
    package = REPO / "mat_viewer"
    root = Path(workspace_root(str(package)))
    assert root == REPO
    assert "site-packages" not in root.parts
    assert "dist-packages" not in root.parts


def test_site_packages_redirects_copies_and_records_a_marker(tmp_path, user_dirs) -> None:
    site = _site_with_legacy_state(tmp_path)
    before = _snapshot(site)

    root = Path(workspace_root(str(site / "mat_viewer")))

    assert root == user_dirs.data
    assert _snapshot(site) == before
    local = root / STATE_DIRNAME
    assert (local / PRESET_FILENAME).read_text(encoding="utf-8") == LEGACY_PRESET
    assert (local / "note.txt").read_text(encoding="utf-8") == "kept\n"
    assert sorted(path.name for path in local.iterdir()) == [
        PRESET_FILENAME,
        "crystal_view_scenes.json",
        "note.txt",
    ]
    recorded = read_migration_marker(install_migration_marker(site, root))
    assert recorded is not None
    assert recorded["status"] == "complete"
    assert recorded["pending"] == []
    markers = sorted(path.name for path in (root / "migrations").iterdir())
    assert markers == [install_migration_marker(site, root).name]


def test_a_new_process_does_not_restore_deleted_state(tmp_path, user_dirs, monkeypatch) -> None:
    site = _site_with_legacy_state(tmp_path)
    monkeypatch.setattr(paths, "installed_container_of_this_package", lambda: site)
    root = Path(workspace_root(str(site / "mat_viewer")))
    copied_preset = root / STATE_DIRNAME / PRESET_FILENAME
    copied_scenes = root / STATE_DIRNAME / "crystal_view_scenes.json"
    copied_preset.unlink()
    copied_scenes.unlink()

    for _ in range(2):
        _new_process(monkeypatch)
        assert Path(workspace_root(str(site / "mat_viewer"))) == root
        paths.prepare_state_root(str(root))

    assert not copied_preset.exists()
    assert not copied_scenes.exists()
    assert (site / STATE_DIRNAME / PRESET_FILENAME).read_text(encoding="utf-8") == LEGACY_PRESET
    # A finished migration also stops the read fallback to the legacy tree.
    assert preset_read_path(str(copied_preset)) == str(copied_preset)
    assert fallback_catalog_roots(str(root)) == []


def test_existing_user_file_is_not_replaced(tmp_path, user_dirs) -> None:
    site = tmp_path / "site-packages"
    local = site / STATE_DIRNAME
    local.mkdir(parents=True)
    (local / PRESET_FILENAME).write_text("OLD", encoding="utf-8")
    user_preset = user_dirs.data / STATE_DIRNAME / PRESET_FILENAME
    user_preset.parent.mkdir(parents=True)
    user_preset.write_text("NEW", encoding="utf-8")

    workspace_root(str(site / "mat_viewer"))

    assert user_preset.read_text(encoding="utf-8") == "NEW"
    assert (local / PRESET_FILENAME).read_text(encoding="utf-8") == "OLD"
    recorded = read_migration_marker(install_migration_marker(site, user_dirs.data))
    assert recorded is not None and recorded["status"] == "complete"


def test_migration_skips_symlinks(tmp_path, user_dirs) -> None:
    site = tmp_path / "site-packages"
    local = site / STATE_DIRNAME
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

    root = Path(workspace_root(str(site / "mat_viewer")))

    assert (root / STATE_DIRNAME / "real.json").read_text(encoding="utf-8") == "real"
    assert not (root / STATE_DIRNAME / "linked.json").exists()
    assert not (root / STATE_DIRNAME / "escape").exists()
    assert secret.read_text(encoding="utf-8") == "secret-bytes"
    assert (local / "linked.json").is_symlink()


def test_failed_copy_reads_legacy_writes_user_dir_and_retries_only_pending(
    tmp_path, user_dirs, monkeypatch
) -> None:
    site = _site_with_legacy_state(tmp_path)
    legacy_preset = site / STATE_DIRNAME / PRESET_FILENAME
    monkeypatch.setattr(paths, "installed_container_of_this_package", lambda: site)
    # The autouse state fixture relocates ``.local``; this test checks the
    # real write location.
    monkeypatch.setattr(presets_core, "LOCAL_STATE_DIRNAME", STATE_DIRNAME)
    real_create = paths._create_exclusive

    def refuse_preset(payload: bytes, dest: Path) -> bool:
        if dest.name == PRESET_FILENAME:
            raise OSError("destination refused the copy")
        return real_create(payload, dest)

    monkeypatch.setattr(paths, "_create_exclusive", refuse_preset)
    root = workspace_root(str(site / "mat_viewer"))
    user_preset = Path(root) / STATE_DIRNAME / PRESET_FILENAME
    copied_scenes = Path(root) / STATE_DIRNAME / "crystal_view_scenes.json"

    assert not user_preset.exists()
    assert copied_scenes.is_file()
    recorded = read_migration_marker(install_migration_marker(site, root))
    assert recorded is not None and recorded["status"] == "incomplete"
    assert [item["dest"] for item in recorded["pending"]] == [f"{STATE_DIRNAME}/{PRESET_FILENAME}"]

    # Read and write locations are separate: the default path is the user
    # file, reads fall back to the legacy preset, and the legacy file is
    # never written.
    assert Path(default_preset_path(root)) == user_preset
    assert Path(preset_read_path(str(user_preset))) == legacy_preset
    with pytest.raises(OSError, match="read-only"):
        save_preset(str(legacy_preset), {"version": 1, "marker": "changed"})
    assert legacy_preset.read_text(encoding="utf-8") == LEGACY_PRESET
    assert fallback_catalog_roots(root) == [os.fspath(site), os.fspath(site / "mat_viewer")]

    # The next process retries the pending preset only; the scene file the
    # user deleted in between is not restored.
    monkeypatch.setattr(paths, "_create_exclusive", real_create)
    copied_scenes.unlink()
    _new_process(monkeypatch)
    assert workspace_root(str(site / "mat_viewer")) == root

    assert user_preset.read_text(encoding="utf-8") == LEGACY_PRESET
    assert not copied_scenes.exists()
    recorded = read_migration_marker(install_migration_marker(site, root))
    assert recorded is not None and recorded["status"] == "complete"
    assert preset_read_path(str(user_preset)) == str(user_preset)
    save_preset(str(user_preset), {"version": 1, "marker": "changed"})
    assert legacy_preset.read_text(encoding="utf-8") == LEGACY_PRESET
    leftovers = [path.name for path in user_preset.parent.iterdir() if path.name.startswith(".")]
    assert leftovers == []


def test_install_tree_without_legacy_state_creates_nothing(tmp_path, user_dirs) -> None:
    site = tmp_path / "site-packages"
    (site / "mat_viewer").mkdir(parents=True)

    assert Path(workspace_root(str(site / "mat_viewer"))) == user_dirs.data
    paths.prepare_state_root(str(user_dirs.data))

    assert not user_dirs.data.exists()


def test_migrate_false_only_computes_the_path(tmp_path, user_dirs) -> None:
    site = _site_with_legacy_state(tmp_path)
    before = _snapshot(site)

    root = workspace_root(str(site / "mat_viewer"), migrate=False)

    assert Path(root) == user_dirs.data
    assert not user_dirs.data.exists()
    assert _snapshot(site) == before


@pytest.mark.timeout(180)
def test_importing_the_viewer_does_not_migrate(tmp_path) -> None:
    """Module constants name the user directory without copying into it."""

    data = tmp_path / "user-data"
    script = f"""
import os
from pathlib import Path
import mat_viewer.distribution.paths as paths

data = Path(os.environ["DATA_ROOT"])
paths.user_data_root = lambda: data
paths.path_is_install_tree = lambda path: True


def refuse(*args, **kwargs):
    raise AssertionError("legacy install state migrated during import")


paths._prepare_install_state = refuse
import mat_viewer.scene.core as scene_core

assert Path(scene_core.WORKSPACE_DIR) == data, scene_core.WORKSPACE_DIR
if os.environ["WITH_APP"] == "1":
    import mat_viewer.app.shared as shared

    assert Path(shared.WORKSPACE_DIR) == data, shared.WORKSPACE_DIR
    expected = data / {STATE_DIRNAME!r} / {PRESET_FILENAME!r}
    assert Path(shared.DEFAULT_PRESET_PATH) == expected, shared.DEFAULT_PRESET_PATH
assert not data.exists()
print("import-ok")
"""
    try:
        import dash  # noqa: F401
    except ImportError:
        with_app = "0"
    else:
        with_app = "1"
    env = os.environ.copy()
    env.update(
        {
            "DATA_ROOT": str(data),
            "WITH_APP": with_app,
            "ATOMAESTRO_CONFIG": str(tmp_path / "absent-config.toml"),
            "PYTHONPATH": str(REPO),
            "PYTHONUNBUFFERED": "1",
        }
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
        check=False,
        timeout=150,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip().splitlines()[-1] == "import-ok"
    assert not data.exists()


def test_save_preset_and_scene_store_refuse_install_tree(tmp_path) -> None:
    site = tmp_path / "site-packages"
    target = site / STATE_DIRNAME / PRESET_FILENAME
    before = target.exists()
    with pytest.raises(OSError, match="read-only"):
        save_preset(str(target), {"version": 1})
    assert target.exists() is before
    store = SceneStore(str(site / STATE_DIRNAME / "crystal_view_scenes.json"))
    with pytest.raises(OSError, match="read-only"):
        store.write_payload({"version": 1, "scenes": []})
    assert not (site / STATE_DIRNAME).exists()


def test_two_users_do_not_share_presets(tmp_path, user_dirs, monkeypatch) -> None:
    site = tmp_path / "site-packages"
    (site / "mat_viewer").mkdir(parents=True)

    def preset_for(owner: str) -> Path:
        data = tmp_path / owner / "data"
        monkeypatch.setattr(paths, "user_data_root", lambda: data)
        root = workspace_root(str(site / "mat_viewer"))
        return Path(root) / STATE_DIRNAME / PRESET_FILENAME

    first = preset_for("user-one")
    save_preset(str(first), {"version": 1, "owner": "user-one"})
    second = preset_for("user-two")

    assert second != first
    assert not second.exists()
    assert load_preset(str(first))["owner"] == "user-one"
    assert not (site / STATE_DIRNAME).exists()


def test_default_catalog_uses_the_packaged_example(tmp_path, user_dirs) -> None:
    site = tmp_path / "site-packages"
    (site / "mat_viewer").mkdir(parents=True)
    before = _snapshot(site)

    root = workspace_root(str(site / "mat_viewer"))
    catalog = get_default_catalog(root_dir=root)

    assert BUNDLED_EXAMPLE_KEY in catalog
    cif_path = Path(catalog[BUNDLED_EXAMPLE_KEY]["cif_path"])
    assert cif_path.is_file()
    # An installed wheel serves the read-only packaged file, which may sit
    # in site-packages. Only writes are kept out of the install tree.
    assert cif_path == Path(bundled_example_path())
    assert cif_path.name == examples.BUNDLED_EXAMPLE_FILENAME
    assert _snapshot(site) == before
    isolated = get_default_catalog(root_dir=str(tmp_path / "scratch"))
    assert BUNDLED_EXAMPLE_KEY not in isolated


def test_zip_import_copies_the_example_into_the_user_cache(
    tmp_path, user_dirs, monkeypatch
) -> None:
    payload = Path(bundled_example_path()).read_bytes()

    class ZippedResource:
        def joinpath(self, *parts: str) -> "ZippedResource":
            return self

        def __str__(self) -> str:
            return str(tmp_path / "atomaestro.zip" / examples.BUNDLED_EXAMPLE_FILENAME)

        def read_bytes(self) -> bytes:
            return payload

    monkeypatch.setattr(examples, "files", lambda package: ZippedResource())

    first = Path(examples.bundled_example_path())

    assert first == user_dirs.cache / examples.BUNDLED_EXAMPLE_FILENAME
    assert first.read_bytes() == payload
    assert Path(examples.bundled_example_path()) == first
    assert sorted(path.name for path in user_dirs.cache.iterdir()) == [first.name]
    assert not user_dirs.data.exists()


def test_exclusive_create_never_overwrites(tmp_path, monkeypatch) -> None:
    state = tmp_path / "state"
    state.mkdir()
    existing = state / "existing.json"
    existing.write_bytes(b"user")

    assert paths._create_exclusive(b"legacy", existing) is False
    assert existing.read_bytes() == b"user"

    def no_hard_links(*args, **kwargs):
        raise OSError(errno.EPERM, "hard links are not supported here")

    monkeypatch.setattr(paths.os, "link", no_hard_links)
    fresh = state / "fresh.json"
    assert paths._create_exclusive(b"legacy", fresh) is True
    assert paths._create_exclusive(b"other", fresh) is False

    assert fresh.read_bytes() == b"legacy"
    assert sorted(path.name for path in state.iterdir()) == ["existing.json", "fresh.json"]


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
