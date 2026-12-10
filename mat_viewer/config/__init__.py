from __future__ import annotations

import copy
import re
import threading
from collections.abc import Iterator, Mapping
from typing import Any

from .loader import delete_user_config, load_config, write_user_config
from .schema import Config

# The user file is not read at import. The first ``current_config()``
# access, or the first lookup through ``CONFIG`` / ``DEFAULT_STYLE``,
# loads it. ``reload_config`` replaces that object in this process only.
_CURRENT_CONFIG: Config | None = None
_CONFIG_LOCK = threading.RLock()

CONFIG_RELOAD_SCOPE = "process"
CONFIG_CROSS_PROCESS_LIMIT = (
    "reload_config replaces the in-process Config object only. Other "
    "processes keep the values they already loaded until they reload or "
    "start again. There is no file watcher and no shared memory. Mappings "
    "already copied with as_dict() or DEFAULT_STYLE.copy() stay at the "
    "old values. Two operating-system users do not share the config file; "
    "two processes of one user share the file but not the loaded object."
)


def _config() -> Config:
    global _CURRENT_CONFIG
    with _CONFIG_LOCK:
        if _CURRENT_CONFIG is None:
            _CURRENT_CONFIG = load_config()
        return _CURRENT_CONFIG


class ConfigProxy:
    """Read-only facade over the currently loaded global config (thread-safe).

    The user file is read on first access, not when this module is imported.
    """

    def __getattr__(self, name: str) -> Any:
        return getattr(_config(), name)

    def as_dict(self) -> dict[str, Any]:
        return _config().as_dict()


class ConfigMapping(Mapping[str, Any]):
    """Live mapping view for legacy module constants such as DEFAULT_STYLE (thread-safe)."""

    def __init__(self, section: str):
        self.section = section

    @property
    def _values(self) -> Mapping[str, Any]:
        return getattr(_config(), self.section).values

    def __getitem__(self, key: str) -> Any:
        return self._values[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def get(self, key: str, default: Any = None) -> Any:
        return self._values.get(key, default)

    def __deepcopy__(self, memo: dict) -> dict[str, Any]:
        return copy.deepcopy(getattr(_config(), self.section).as_dict(), memo)

    def copy(self) -> dict[str, Any]:
        return getattr(_config(), self.section).as_dict()


CONFIG = ConfigProxy()
DEFAULT_STYLE = ConfigMapping("style")
CUBE_CONFIG = ConfigMapping("cube")
COLOR_CONFIG = ConfigMapping("colors")
MCK_OVERRIDES = ConfigMapping("mck_overrides")


def reload_config(path: str | None = None, *, overrides: Mapping[str, Any] | None = None) -> Config:
    """Replace the process-local config.

    Other processes do not observe this call. A copied mapping does not
    update either. See ``CONFIG_CROSS_PROCESS_LIMIT``.
    """

    global _CURRENT_CONFIG
    with _CONFIG_LOCK:
        _CURRENT_CONFIG = load_config(path, overrides=overrides)
        return _CURRENT_CONFIG


def current_config() -> Config:
    """Return the process-local config, loading the user file on first use."""

    return _config()


def _normalize_element_symbol(symbol: str) -> str:
    match = re.match(r"\s*([A-Z][a-z]?)", str(symbol or ""))
    return match.group(1) if match else str(symbol or "")


def element_color(
    symbol: str,
    *,
    light: bool = False,
    theme: str = "canonical",
) -> str:
    """Resolve an element through the canonical semantic palette.

    ``theme="canonical"`` is the default for every renderer.  ``theme="cpk"``
    is an explicit compatibility theme for cube/orbital callers that want the
    historical bright palette; it is never selected implicitly by a backend.
    """
    symbol = _normalize_element_symbol(symbol)
    with _CONFIG_LOCK:
        active = _config()
        normalized_theme = str(theme or "canonical").strip().lower()
        if normalized_theme in {"canonical", "scene", "default"}:
            palette = active.colors.get(
                "elements_light" if light else "elements", {}
            )
        elif normalized_theme == "cpk":
            if light:
                raise ValueError("the cpk theme does not provide a light variant")
            palette = active.cube.get("element_colors", {})
        else:
            raise ValueError("theme must be 'canonical' or 'cpk'")
    return str(palette.get(symbol, palette.get("default", "#808080")))


def atom_radius(symbol: str) -> float:
    symbol = _normalize_element_symbol(symbol)
    with _CONFIG_LOCK:
        radii = _config().colors.get("atom_radius", {})
    return float(radii.get(symbol, radii.get("default", 0.18)))


def covalent_radius(symbol: str) -> float:
    symbol = _normalize_element_symbol(symbol)
    with _CONFIG_LOCK:
        radii = _config().colors.get("covalent_radius", {})
    return float(radii.get(symbol, 0.80))


def vdw_radius(symbol: str) -> float:
    """Return MolCrysKit's tabulated van der Waals radius in angstroms.

    MolCrysKit's table uses Bondi radii for the usual organic elements
    (A. Bondi, J. Phys. Chem. 1964, 68, 441), including carbon at 1.70 Å,
    and the heavier-element fallback documented on that table. The lookup
    reads ``molcrys_kit.constants`` directly. It does not consult
    ``mck_overrides.vdw_radius_overrides`` (a bond-perception override) and
    it does not substitute covalent radii or the compact display table.
    An element the table does not list raises ``ValueError``.
    """
    symbol = _normalize_element_symbol(symbol)
    from molcrys_kit.constants import get_vdw_radius, has_vdw_radius

    if not symbol or not has_vdw_radius(symbol):
        raise ValueError(
            "MolCrysKit van der Waals table has no radius for element "
            f"{symbol!r}"
        )
    radius = float(get_vdw_radius(symbol))
    if not (radius > 0.0):
        raise ValueError(
            f"MolCrysKit van der Waals radius for {symbol!r} must be positive"
        )
    return radius


__all__ = [
    "COLOR_CONFIG",
    "CONFIG",
    "CUBE_CONFIG",
    "ConfigMapping",
    "DEFAULT_STYLE",
    "MCK_OVERRIDES",
    "CONFIG_CROSS_PROCESS_LIMIT",
    "CONFIG_RELOAD_SCOPE",
    "atom_radius",
    "covalent_radius",
    "vdw_radius",
    "current_config",
    "delete_user_config",
    "element_color",
    "load_config",
    "reload_config",
    "write_user_config",
]
