"""User state directories and the install-tree write boundary.

A source checkout stores ``.local`` under the repository. After
``pip install``, the parent of ``mat_viewer`` is site-packages. Presets
and scene files must not be created there. ``platformdirs`` supplies the
per-user directory instead.

Migration copies legacy install state into that directory. It does not
delete the source, does not replace a file the user directory already
has, and does not follow a symlink. If the copy fails, readers may still
open the legacy file. Writers still refuse any path inside an installed
distribution.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path


APP_NAME = "atomaestro"
LEGACY_CONFIG_APP = "mattervis"
STATE_DIRNAME = ".local"
ROOT_CATALOG_FILENAME = "catalog.local.json"
PRESET_FILENAME = "crystal_view_preset.json"
_INSTALL_DIR_NAMES = frozenset({"site-packages", "dist-packages"})
_LOCK = threading.Lock()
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
    """Per-user data directory. This is not created until state is migrated."""

    return Path(_platformdirs().user_data_dir(APP_NAME, appauthor=False))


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


def _copy_regular_file(source: Path, dest: Path, dest_root: Path) -> bool:
    """Copy one regular file. ``False`` means the copy was attempted and failed."""

    if source.is_symlink() or not source.is_file():
        return True
    if not _within(dest, dest_root):
        return True
    if dest.exists():
        return True
    dest.parent.mkdir(parents=True, exist_ok=True)
    temporary = dest.with_name(dest.name + ".migrate-tmp")
    try:
        temporary.write_bytes(source.read_bytes())
        os.replace(temporary, dest)
    except OSError:
        try:
            temporary.unlink()
        except OSError:
            pass
        return False
    return True


def _copy_tree(source: Path, dest: Path) -> bool:
    if source.is_symlink() or not source.is_dir():
        return True
    try:
        dest.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False
    copied = True
    for dirpath, dirnames, filenames in os.walk(source, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = [
            name for name in dirnames if not (current / name).is_symlink()
        ]
        relative = current.relative_to(source)
        target_dir = dest.joinpath(*relative.parts)
        if not _within(target_dir, dest):
            dirnames.clear()
            continue
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            dirnames.clear()
            copied = False
            continue
        for name in filenames:
            copied = _copy_regular_file(current / name, target_dir / name, dest) and copied
    return copied


def migrate_legacy_install_state(container: Path, dest_root: Path) -> bool:
    """Copy install-tree state into ``dest_root`` without removing the source.

    Existing destination files win, so a later run cannot clobber a user
    edit with the older site-packages copy. Symlinks are left behind
    rather than followed. ``False`` means a copy failed and a later call
    in this process may try again. The source is never deleted.
    """

    try:
        dest_root.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False
    copied = True
    for source_root in legacy_state_directories(container):
        copied = _copy_tree(source_root / STATE_DIRNAME, dest_root / STATE_DIRNAME) and copied
        copied = _copy_regular_file(
            source_root / ROOT_CATALOG_FILENAME,
            dest_root / ROOT_CATALOG_FILENAME,
            dest_root,
        ) and copied
    return copied


def state_root_for(candidate: str) -> str:
    """Use ``candidate`` in a checkout. Redirect an install tree to user data.

    The redirect copies legacy ``.local`` state once per process, user
    directory, and install container. A checkout path is returned
    unchanged and does not create a user directory.
    """

    absolute = os.path.abspath(candidate)
    if not path_is_install_tree(absolute):
        return absolute
    dest = user_data_root()
    container = install_container_for(absolute)
    key = (os.path.realpath(container), os.path.realpath(dest))
    with _LOCK:
        if key not in _PREPARED:
            if migrate_legacy_install_state(container, dest):
                _PREPARED.add(key)
    return os.fspath(dest)


def application_state_root() -> str:
    """Default viewer root: the repository, or the user data directory."""

    package = Path(__file__).resolve().parents[1]
    return state_root_for(str(package.parent))


def _user_state_selected(primary: str) -> bool:
    container = installed_container_of_this_package()
    if container is None:
        return False
    try:
        return _same(primary, user_data_root())
    except OSError:
        return False


def fallback_catalog_roots(primary: str) -> list[str]:
    """Legacy install directories to read when the user copy is incomplete."""

    if not _user_state_selected(primary):
        return []
    container = installed_container_of_this_package()
    if container is None:
        return []
    return [os.fspath(root) for root in legacy_state_directories(container)]


def fallback_preset_file(primary: str) -> str | None:
    """Readable legacy preset when the user-directory copy is absent.

    The returned path may sit inside site-packages. Callers may load it.
    ``save_preset`` still refuses to write it.
    """

    if not _user_state_selected(primary):
        return None
    container = installed_container_of_this_package()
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


def readable_legacy_config() -> Path | None:
    """Legacy config file when it is a real file inside its own directory.

    A symlink that resolves outside ``~/.config/mattervis`` is ignored.
    """

    source = legacy_config_file()
    if not source.is_file() or path_is_install_tree(source):
        return None
    if source.is_symlink() and not _within(source, source.parent):
        return None
    return source


def migrate_legacy_config() -> None:
    """Copy ``~/.config/mattervis/config.toml`` to the platform config path.

    An explicit ``ATOMAESTRO_CONFIG`` or ``MATTERVIS_CONFIG`` selects a
    file and skips this copy. The source is kept. A destination that
    already exists is kept. A symlink that leaves the legacy directory
    is not copied.
    """

    if os.environ.get("ATOMAESTRO_CONFIG") or os.environ.get("MATTERVIS_CONFIG"):
        return
    destination = user_config_file()
    source = readable_legacy_config()
    if source is None or destination.exists():
        return
    temporary = destination.with_name(destination.name + ".migrate-tmp")
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_bytes(source.read_bytes())
        os.replace(temporary, destination)
    except OSError:
        try:
            temporary.unlink()
        except OSError:
            pass


__all__ = [
    "APP_NAME",
    "PRESET_FILENAME",
    "ROOT_CATALOG_FILENAME",
    "STATE_DIRNAME",
    "application_state_root",
    "assert_outside_install_tree",
    "fallback_catalog_roots",
    "fallback_preset_file",
    "legacy_config_file",
    "migrate_legacy_config",
    "path_is_install_tree",
    "readable_legacy_config",
    "state_root_for",
    "user_config_file",
    "user_data_root",
]
