"""User state directories and the install-tree write boundary.

A source checkout stores ``.local`` under the repository. After
``pip install``, the parent of ``mat_viewer`` is site-packages. Presets
and scene files must not be created there. ``platformdirs`` supplies the
per-user directory instead.

Migration copies legacy install state into that directory. It does not
delete the source and does not replace a file the user directory already
has. Install-tree symlinks are skipped. The legacy config path is read
through a symlink, because dotfile managers link it. A marker under
``<user data>/migrations`` records each migration and any file still
pending, so no later process copies a migrated file again after the user
deletes or resets it.

While an install-tree migration is unfinished, presets and catalog files
may still be read from the legacy tree. Scene files and upload manifests
have no such fallback. ``save_preset``, ``SceneStore.write_payload``, and
``write_user_config`` refuse a path inside an installed distribution.

Nothing here runs at import. ``migrate=False`` only computes a location:
it neither copies nor creates a directory.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import tempfile
import threading
from typing import Any


APP_NAME = "atomaestro"
LEGACY_CONFIG_APP = "mattervis"
STATE_DIRNAME = ".local"
ROOT_CATALOG_FILENAME = "catalog.local.json"
PRESET_FILENAME = "crystal_view_preset.json"
MIGRATION_DIRNAME = "migrations"
CONFIG_MIGRATION_MARKER = "legacy-config.json"
MIGRATION_MARKER_VERSION = 1
_INSTALL_DIR_NAMES = frozenset({"site-packages", "dist-packages"})
_LOCK = threading.Lock()
# In-process memo only. The persistent record is the migration marker.
_PREPARED: set[tuple[str, str]] = set()


def _platformdirs():
    try:
        import platformdirs
    except ImportError as exc:  # pragma: no cover - declared runtime dependency
        raise ImportError(
            "platformdirs is required to locate the Atomaestro user "
            "directory. Reinstall atomaestro so its dependencies are present."
        ) from exc
    return platformdirs


def user_data_root() -> Path:
    """Per-user data directory. It is not created until state is written."""

    return Path(_platformdirs().user_data_dir(APP_NAME, appauthor=False))


def user_cache_root() -> Path:
    """Per-user cache directory. It is not created until a file is cached."""

    return Path(_platformdirs().user_cache_dir(APP_NAME, appauthor=False))


def user_config_file() -> Path:
    """TOML override written for this user. The legacy MatterVis path is separate."""

    return Path(_platformdirs().user_config_dir(APP_NAME, appauthor=False)) / "config.toml"


def legacy_config_file() -> Path:
    """Historical config path.

    The previous loader always used ``~/.config/mattervis/config.toml``
    and ignored ``XDG_CONFIG_HOME``. Keep that exact path as the migration
    source so an existing file is still found.
    """

    return Path.home() / ".config" / LEGACY_CONFIG_APP / "config.toml"


def _same(left: str | os.PathLike[str], right: str | os.PathLike[str]) -> bool:
    return os.path.realpath(left) == os.path.realpath(right)


def _within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


def _discard(path: str | os.PathLike[str]) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def distribution_container(path: str | os.PathLike[str]) -> Path | None:
    """Directory that contains the ``mat_viewer`` package, when one is visible."""

    resolved = Path(path).resolve()
    for parent in (resolved, *resolved.parents):
        if parent.name == "mat_viewer" and (parent / "__init__.py").is_file():
            return parent.parent
        if parent.parent == parent:
            break
    if (resolved / "mat_viewer" / "__init__.py").is_file():
        return resolved
    return None


def path_is_install_tree(path: str | os.PathLike[str]) -> bool:
    """True when ``path`` is inside a pip install tree rather than a checkout.

    A checkout has ``pyproject.toml`` next to ``mat_viewer``, including an
    editable install whose ``__file__`` still points at the repository.
    ``site-packages`` and ``dist-packages`` are install trees even when a
    checkout was copied into a directory with that name. A ``--target``
    directory is an install tree when it has ``*.dist-info`` and no
    project file.
    """

    resolved = Path(path).resolve()
    if any(part.lower() in _INSTALL_DIR_NAMES for part in resolved.parts):
        return True
    container = distribution_container(resolved)
    if container is None and (resolved / "mat_viewer").is_dir():
        container = resolved
    if container is None:
        return False
    if (container / "pyproject.toml").is_file() and (container / "mat_viewer").is_dir():
        return False
    return any(container.glob("*.dist-info"))


def install_container_for(path: str | os.PathLike[str]) -> Path:
    """site-packages (or the ``--target`` directory) that holds this path."""

    resolved = Path(path).resolve()
    for parent in (resolved, *resolved.parents):
        if parent.name.lower() in _INSTALL_DIR_NAMES:
            return parent
        if parent.parent == parent:
            break
    container = distribution_container(resolved)
    if container is not None:
        return container
    return resolved


def installed_container_of_this_package() -> Path | None:
    """Install tree holding the running package, or ``None`` in a checkout."""

    package = Path(__file__).resolve().parents[1]
    if path_is_install_tree(package) or path_is_install_tree(package.parent):
        return install_container_for(package)
    return None


def assert_outside_install_tree(path: str | os.PathLike[str]) -> None:
    """Raise ``OSError`` instead of creating a file inside an install tree."""

    if path_is_install_tree(path):
        resolved = os.path.realpath(path)
        raise OSError(
            f"refusing to write {resolved}: an installed distribution is "
            "read-only. Atomaestro state belongs in the user data directory "
            f"({user_data_root()})."
        )


def legacy_state_directories(container: Path) -> list[Path]:
    """Old writable roots next to an installed package.

    Both ``site-packages/.local`` and ``site-packages/mat_viewer/.local``
    were produced by the previous parent-of-package calculation.
    """

    roots: list[Path] = []
    seen: set[str] = set()

    def add(candidate: Path) -> None:
        key = os.path.realpath(candidate)
        if key in seen:
            return
        seen.add(key)
        roots.append(candidate)

    add(container)
    if container.name == "mat_viewer":
        add(container.parent)
    else:
        child = container / "mat_viewer"
        if child.exists():
            add(child)
    return roots


# --- persistent migration markers -------------------------------------------


def migration_marker_dir(root: str | os.PathLike[str] | None = None) -> Path:
    """Directory of migration markers inside the user data directory.

    ``root`` overrides the user data directory. Nothing is created until
    a marker is written.
    """

    base = Path(root) if root is not None else user_data_root()
    return base / MIGRATION_DIRNAME


def config_migration_marker() -> Path:
    """Marker for the legacy ``~/.config/mattervis/config.toml`` migration."""

    return migration_marker_dir() / CONFIG_MIGRATION_MARKER


def install_migration_marker(
    container: str | os.PathLike[str], dest_root: str | os.PathLike[str]
) -> Path:
    """Marker for one install container migrated into ``dest_root``."""

    digest = hashlib.sha256(os.fsencode(os.path.realpath(container))).hexdigest()[:16]
    return migration_marker_dir(dest_root) / f"install-state-{digest}.json"


def read_migration_marker(marker: str | os.PathLike[str]) -> dict[str, Any] | None:
    """Recorded migration, or ``None`` when no marker exists.

    A marker that exists but cannot be parsed counts as a finished
    migration with nothing pending, so a damaged file never causes a
    second copy.
    """

    try:
        raw = Path(marker).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _write_marker(marker: Path, record: dict[str, Any]) -> bool:
    """Write ``marker`` atomically. ``False`` when it could not be written.

    The JSON goes to a unique temporary file in the marker directory and
    ``os.replace`` moves it into place, so a reader sees either the old
    marker or the complete new one.
    """

    payload = {"version": MIGRATION_MARKER_VERSION, **record}
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(
            prefix=f".{marker.name}.", suffix=".tmp", dir=marker.parent
        )
    except OSError:
        return False
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, marker)
    except OSError:
        _discard(temporary)
        return False
    return True


# --- exclusive file creation -------------------------------------------------


def _create_exclusive_direct(payload: bytes, dest: Path) -> bool:
    """``O_EXCL`` create for a filesystem without hard links."""

    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    try:
        descriptor = os.open(dest, flags, 0o600)
    except FileExistsError:
        return False
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
    except OSError:
        _discard(dest)
        raise
    return True


def _create_exclusive(payload: bytes, dest: Path) -> bool:
    """Create ``dest`` with ``payload`` unless something is already there.

    The bytes go to a unique temporary file in ``dest``'s directory and
    ``os.link`` publishes it. The link fails when ``dest`` exists, so a
    concurrent writer is never overwritten and nobody reads a partial
    file. A filesystem without hard links falls back to an ``O_EXCL``
    create. ``False`` means ``dest`` already existed. Other failures
    raise ``OSError``; no temporary file is left behind.
    """

    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{dest.name}.", suffix=".migrate", dir=dest.parent
    )
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temporary, dest)
        except FileExistsError:
            return False
        except OSError:
            return _create_exclusive_direct(payload, dest)
        return True
    finally:
        _discard(temporary)


def _copy_new_file(source: Path, dest: Path) -> bool:
    """Copy one regular file unless ``dest`` exists. ``False`` on an OS error."""

    if os.path.lexists(dest):
        return True
    try:
        payload = source.read_bytes()
        dest.parent.mkdir(parents=True, exist_ok=True)
        _create_exclusive(payload, dest)
    except OSError:
        return False
    return True


# --- install-tree state ------------------------------------------------------


def _legacy_files(container: Path) -> list[tuple[Path, PurePosixPath]]:
    """Regular legacy files and their path relative to the user data root."""

    planned: list[tuple[Path, PurePosixPath]] = []
    for source_root in legacy_state_directories(container):
        state = source_root / STATE_DIRNAME
        if state.is_dir() and not state.is_symlink():
            for dirpath, dirnames, filenames in os.walk(state, followlinks=False):
                current = Path(dirpath)
                dirnames[:] = sorted(
                    name for name in dirnames if not (current / name).is_symlink()
                )
                relative = current.relative_to(state).parts
                for name in sorted(filenames):
                    source = current / name
                    if source.is_symlink() or not source.is_file():
                        continue
                    planned.append((source, PurePosixPath(STATE_DIRNAME, *relative, name)))
        catalog = source_root / ROOT_CATALOG_FILENAME
        if not catalog.is_symlink() and catalog.is_file():
            planned.append((catalog, PurePosixPath(ROOT_CATALOG_FILENAME)))
    return planned


def _pending_files(
    recorded: dict[str, Any], container: Path
) -> list[tuple[Path, PurePosixPath]]:
    """Files an earlier pass failed to copy, limited to this container."""

    roots = legacy_state_directories(container)
    pending = recorded.get("pending")
    planned: list[tuple[Path, PurePosixPath]] = []
    for item in pending if isinstance(pending, list) else ():
        if not isinstance(item, dict):
            continue
        source, relative = item.get("source"), item.get("dest")
        if not isinstance(source, str) or not isinstance(relative, str):
            continue
        target = PurePosixPath(relative)
        if not target.parts or target.is_absolute() or ".." in target.parts:
            continue
        path = Path(source)
        if path.is_symlink() or not path.is_file():
            continue
        if not any(_within(path, root) for root in roots):
            continue
        planned.append((path, target))
    return planned


def install_migration_finished(
    container: str | os.PathLike[str], dest_root: str | os.PathLike[str]
) -> bool:
    """True when a marker records this migration with nothing pending."""

    recorded = read_migration_marker(install_migration_marker(container, dest_root))
    return recorded is not None and not recorded.get("pending")


def migrate_legacy_install_state(container: Path, dest_root: Path) -> bool:
    """Copy install-tree state into ``dest_root`` once, across processes.

    The first pass copies every regular legacy file that ``dest_root``
    does not already have, then writes a marker under
    ``dest_root/migrations``. With that marker in place no process copies
    those files again, so a preset or scene file the user later deletes
    stays deleted. A file whose copy failed is listed in the marker, and
    a later pass retries only the listed files.

    An install tree without legacy state creates nothing. Symlinks are
    skipped. The source is never modified. ``True`` means no further pass
    is needed. ``False`` means a copy or the marker write failed.
    """

    container = Path(container)
    dest_root = Path(dest_root)
    marker = install_migration_marker(container, dest_root)
    recorded = read_migration_marker(marker)
    if recorded is None:
        planned = _legacy_files(container)
        if not planned:
            return True
    elif recorded.get("pending"):
        planned = _pending_files(recorded, container)
    else:
        return True
    failed: list[dict[str, str]] = []
    for source, relative in planned:
        target = dest_root.joinpath(*relative.parts)
        if not _within(target, dest_root):
            continue
        if not _copy_new_file(source, target):
            failed.append({"source": os.fspath(source), "dest": relative.as_posix()})
    written = _write_marker(
        marker,
        {
            "kind": "install-state",
            "source": os.path.realpath(container),
            "status": "incomplete" if failed else "complete",
            "pending": failed,
        },
    )
    return written and not failed


def _prepare_install_state(container: Path, dest: Path) -> None:
    key = (os.path.realpath(container), os.path.realpath(dest))
    with _LOCK:
        if key in _PREPARED:
            return
        if migrate_legacy_install_state(container, dest):
            _PREPARED.add(key)


def state_root_for(candidate: str, *, migrate: bool = True) -> str:
    """Use ``candidate`` in a checkout. Redirect an install tree to user data.

    With ``migrate=True`` the redirect first runs
    ``migrate_legacy_install_state`` for that install container.
    ``migrate=False`` only computes the path; module-level constants use
    it so an import copies nothing and creates no directory. A checkout
    path is returned unchanged.
    """

    absolute = os.path.abspath(candidate)
    if not path_is_install_tree(absolute):
        return absolute
    dest = user_data_root()
    if migrate:
        _prepare_install_state(install_container_for(absolute), dest)
    return os.fspath(dest)


def prepare_state_root(root: str | os.PathLike[str]) -> None:
    """Migrate legacy state when ``root`` is this install's user data directory.

    ``ViewerBackend`` calls this before it reads presets, scenes, or the
    upload manifest. A checkout, or any other ``root``, is left alone.
    """

    container = installed_container_of_this_package()
    if container is None:
        return
    dest = user_data_root()
    try:
        if not _same(root, dest):
            return
    except OSError:
        return
    _prepare_install_state(container, dest)


def application_state_root(*, migrate: bool = True) -> str:
    """Default viewer root: the repository, or the user data directory."""

    package = Path(__file__).resolve().parents[1]
    return state_root_for(str(package.parent), migrate=migrate)


def _legacy_read_container(primary: str) -> Path | None:
    """Install container whose legacy files ``primary`` may still read.

    Reads fall back only while ``primary`` is this install's user data
    directory and its migration has not finished.
    """

    container = installed_container_of_this_package()
    if container is None:
        return None
    try:
        dest = user_data_root()
        if not _same(primary, dest):
            return None
    except OSError:
        return None
    if install_migration_finished(container, dest):
        return None
    return container


def fallback_catalog_roots(primary: str) -> list[str]:
    """Legacy install directories to read while migration is unfinished."""

    container = _legacy_read_container(primary)
    if container is None:
        return []
    return [os.fspath(root) for root in legacy_state_directories(container)]


def fallback_preset_file(primary: str) -> str | None:
    """Readable legacy preset while migration is unfinished.

    The returned path may sit inside site-packages. Callers may load it.
    ``save_preset`` still refuses to write it.
    """

    container = _legacy_read_container(primary)
    if container is None:
        return None
    for root in legacy_state_directories(container):
        candidate = root / STATE_DIRNAME / PRESET_FILENAME
        if candidate.is_symlink() or not candidate.is_file():
            continue
        if not _within(candidate, root / STATE_DIRNAME):
            continue
        return os.fspath(candidate)
    return None


def fallback_preset_for(path: str | os.PathLike[str]) -> str | None:
    """Legacy preset to read in place of ``path`` while migration is unfinished.

    Only this install's default user preset,
    ``<user data>/.local/crystal_view_preset.json``, has a fallback. Any
    other path, and every path in a checkout, returns ``None``.
    """

    if installed_container_of_this_package() is None:
        return None
    try:
        root = user_data_root()
        if not _same(path, root / STATE_DIRNAME / PRESET_FILENAME):
            return None
    except OSError:
        return None
    return fallback_preset_file(os.fspath(root))


# --- legacy config -----------------------------------------------------------


def readable_legacy_config() -> Path | None:
    """Legacy config path when it names a readable file.

    A symlink is followed. Dotfile managers such as GNU Stow or
    home-manager link this path to a file elsewhere, and the previous
    loader read through the link. Migration copies the target's bytes,
    never the link. A path inside an install tree is ignored.
    """

    source = legacy_config_file()
    try:
        if not source.is_file():
            return None
    except OSError:
        return None
    if path_is_install_tree(source):
        return None
    return source


def legacy_config_migrated() -> bool:
    """True once the legacy config was copied, found redundant, or reset."""

    return read_migration_marker(config_migration_marker()) is not None


def migrate_legacy_config() -> None:
    """Copy ``~/.config/mattervis/config.toml`` to the platform config path once.

    An explicit ``ATOMAESTRO_CONFIG`` or ``MATTERVIS_CONFIG`` selects a
    file and skips this copy. The source is kept. A destination that
    already exists is kept. After a copy, or when the destination was
    already there, the config marker records the outcome. No later call
    copies the legacy file again, including after ``DELETE /config``
    removes the platform file. A failed copy writes no marker: the next
    load retries and reads the legacy file meanwhile.
    """

    if os.environ.get("ATOMAESTRO_CONFIG") or os.environ.get("MATTERVIS_CONFIG"):
        return
    marker = config_migration_marker()
    if read_migration_marker(marker) is not None:
        return
    source = readable_legacy_config()
    if source is None:
        return
    destination = user_config_file()
    outcome = "kept-existing"
    if not os.path.lexists(destination):
        try:
            payload = source.read_bytes()
            destination.parent.mkdir(parents=True, exist_ok=True)
            if _create_exclusive(payload, destination):
                outcome = "copied"
        except OSError:
            return
    _write_marker(
        marker,
        {"kind": "legacy-config", "source": os.fspath(source), "status": outcome},
    )


def abandon_legacy_config_migration() -> bool:
    """Record that the legacy config must not be copied or read again.

    ``delete_user_config()`` calls this before it removes the platform
    file, so the next load does not bring the legacy values back.
    Nothing is written when no legacy file exists. ``False`` means the
    marker could not be written.
    """

    marker = config_migration_marker()
    if read_migration_marker(marker) is not None:
        return True
    source = readable_legacy_config()
    if source is None:
        return True
    return _write_marker(
        marker,
        {"kind": "legacy-config", "source": os.fspath(source), "status": "abandoned"},
    )


__all__ = [
    "APP_NAME",
    "CONFIG_MIGRATION_MARKER",
    "MIGRATION_DIRNAME",
    "PRESET_FILENAME",
    "ROOT_CATALOG_FILENAME",
    "STATE_DIRNAME",
    "abandon_legacy_config_migration",
    "application_state_root",
    "assert_outside_install_tree",
    "config_migration_marker",
    "fallback_catalog_roots",
    "fallback_preset_file",
    "fallback_preset_for",
    "install_migration_finished",
    "install_migration_marker",
    "legacy_config_file",
    "legacy_config_migrated",
    "migrate_legacy_config",
    "migrate_legacy_install_state",
    "migration_marker_dir",
    "path_is_install_tree",
    "prepare_state_root",
    "read_migration_marker",
    "readable_legacy_config",
    "state_root_for",
    "user_cache_root",
    "user_config_file",
    "user_data_root",
]
