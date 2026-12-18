from __future__ import annotations

import copy
from collections.abc import Mapping
import json
import os
import secrets
import stat
import time
from typing import Any, Dict, Iterable, Optional

import numpy as np


DEFAULT_STYLE = {
    "display_mode": "formula_unit",
    "atom_scale": 1.0,
    "bond_radius": 0.15,
    "material": "mesh",
    "style": "ball_stick",
    "disorder": "opacity",
    "major_opacity": 1.0,
    "minor_opacity": 0.35,
    "minor_wireframe": False,
    "minor_bond_scale": 0.82,
    "show_labels": False,
    "show_axes": True,
    "show_title": True,
    "show_hydrogen": True,
    # ``formula_unit`` is a compact molecular selection, not a conventional
    # cell slice. Keep the box off until ``unit_cell`` is requested.
    "show_unit_cell": False,
    "show_minor_only": False,
    "depth_cue_enabled": False,
    "fade_periodic_bonds": None,  # unset: resolved per scene
    "periodic_bond_opacity": 0.0,
    "projection": "perspective",
    "camera_eye_distance": 1.8,
    "background": "#FFFFFF",
    "label_color": "#111111",
    "minor_label_color": "#666666",
    "axis_scale": 0.14,
    "axis_color": "#666666",
    "axis_opacity": 0.72,
    "axes_labels": ["a", "b", "c"],
    # Corner axis-key overlay: a compact triad rendered as Plotly paper-coord
    # annotations so the labels sit cleanly inside a figure corner and can
    # never be clipped by the 3D viewport or a caller's outer axes. The
    # in-app ``show_axes`` checkbox feeds the same overlay (it used to
    # render a 3D cylinder shaft in world space, which foreshortened to a
    # stub on cameras aligned with a lattice vector and cut a long line
    # through the structure on oblique cameras). Set ``show_axis_key`` only
    # when a caller wants the publication-style triad with explicit
    # ``axis_key_*`` paper-coord controls; the in-app default uses the
    # ``axis_scale`` slider instead.
    "show_axis_key": False,
    # Single-anchor triad compass: this is the SHARED tail position
    # for all three lattice arrows (paper coords). Pushed in from the
    # absolute corner so down-pointing arrows still have room for
    # their labels below the tip without clipping past the figure
    # edge. Old row-stacked layout used 0.05,0.07 -- safe for vertical
    # rows but too close to the corner for an omnidirectional triad.
    "axis_key_anchor": [0.10, 0.18],      # shared paper-coord tail
    "axis_key_row_gap": 0.095,            # legacy field, unused by the triad
    "axis_key_arrow_len": 0.085,          # legacy field, unused by the triad
    "axis_key_label_pad": 0.045,          # legacy field, unused by the triad
    "axis_key_pixel_length": 50.0,        # max arrow length in pixels
    "axis_key_label_pixel_offset": 10.0,  # label push past arrow tip
    "axis_key_arrow_head": 3,             # Plotly arrowhead style id
    "axis_key_dot_threshold": 0.05,       # rel-magnitude threshold for dot
    "axis_key_dot_radius_px": 4.0,        # dot radius in pixels
    "axis_key_font_size": 13,             # label font size (points)
    "axis_key_color": "#2F2F2F",
    "axis_key_label_order": ["c", "b", "a"],  # top→bottom stacking order
    "axis_key_italic": True,
    "fast_rendering": False,
    "topology_enabled": False,
    "monochrome": False,
    "ortep_probability": 0.5,
    "ortep_adp_mode": None,
    # Flat and billboard outlines. marginal_2d is the 2D confidence contour.
    # ellipsoid_silhouette is the explicit 3D probability silhouette.
    "ortep_outline_contour": "marginal_2d",
    "ortep_mode": "ortep_solid",
    "ortep_mode_minor": None,
    "ortep_octant_shading": False,
    "ortep_octant_shadow_color": "#000000",
    "ortep_octant_shadow_alpha": 0.18,
    # Hatch shading: camera-facing halves of the three principal sections
    # plus surface arcs in the octant that faces the camera. A section
    # viewed straight on stays a closed silhouette. Mutually compatible
    # with the solid-fill octant shading above; callers normally pick one
    # via ``ortep_mode``.
    "ortep_octant_hatching": False,
    "ortep_octant_hatch_color": "#1A1A1A",
    "ortep_octant_hatch_linewidth": 1.4,
    "ortep_octant_hatch_lines": 5,
    "ortep_octant_hatch_arc_pts": 16,
    "ortep_octant_edge_color": "#0F0F0F",
    "ortep_octant_edge_linewidth": 1.9,
    # Silhouette outline (the dark line that gives ORTEP its "open ellipsoid"
    # publication look).  When false the white Mesh3d body merges with a
    # white background; turn this on for any "ortep_hatch" / "ortep_octant"
    # rendering on light backgrounds.
    "ortep_silhouette_outline": False,
    "ortep_silhouette_color": "#1A1A1A",
    "ortep_silhouette_linewidth": 1.4,
    # White (or other) filled billboard disk per atom.  Drawn between the
    # bond strokes and the silhouette outline so bonds don't show through
    # the atom region.  Only meaningful when ``ortep_octant_hatching`` is
    # on (otherwise the Mesh3d body provides the same coverage).
    "ortep_atom_fill": False,
    "ortep_atom_fill_color": "#FFFFFF",
    "ortep_z_lift_fill":    0.04,   # white disk lifted toward camera (Å)
    "ortep_z_lift_hatch":   0.06,   # hatch lifted further (so it sits over the disk)
    "ortep_z_lift_outline": 0.07,   # silhouette lifted most (so it sits on top of all)
    # Force every bond half to a single hex colour.  Empty string keeps the
    # default per-atom split-colour behaviour.  Used by publication ORTEP
    # presets to render bonds as plain black ink without flipping the
    # ``monochrome`` flag (which would also blacken atom fills).
    "force_bond_color": "",
    # Optional hex-colour overrides for elements not in the vendored palette,
    # or to re-skin existing ones for publication figures. The ``elements``
    # dict takes precedence over ``elements_light`` for both primary colour
    # and highlight colour. Keys are element symbols (e.g. ``"I"``, ``"Na"``).
    "element_colors": {},
    "element_colors_light": {},
}

# Global config owns the effective default style. The literal above remains as
# the historical table of record for readers of this file; this live mapping is
# what callers import so config reloads are visible to `dict(DEFAULT_STYLE)`.
from ..config import DEFAULT_STYLE as DEFAULT_STYLE  # noqa: E402,F811

ORTEP_MODES = {
    "ortep_solid": {
        "ortep_octant_shading": False,
    },
    "ortep_octant": {
        "ortep_octant_shading": True,
    },
    # Publication hatch: white open ellipsoid, dark silhouette, the
    # camera-facing halves of the three principal sections, and hatch arcs
    # in the octant that faces the camera.
    "ortep_hatch": {
        "ortep_octant_shading": False,
        "ortep_octant_hatching": True,
        "ortep_silhouette_outline": True,
        "ortep_atom_fill": True,
    },
}

MONOCHROME_STYLE = {
    "monochrome": True,
    "label_color": "#000000",
    "element_colors": {},
    "element_colors_light": {},
}

DEFAULT_CATALOG = {
    "DAP-4": {
        "title": "DAP-4  (P1, Z=12)",
        "relative_cif": os.path.join("scripts", "data", "DAP-4.cif"),
    },
}

LOCAL_STATE_DIRNAME = ".local"
LOCAL_PRESET_FILENAME = "crystal_view_preset.json"
LOCAL_CATALOG_FILENAMES = (
    "catalog.local.json",
    os.path.join(LOCAL_STATE_DIRNAME, "catalog.local.json"),
)

DEFAULT_STRUCTURE_PRESETS = {
    "DAP-4": {
        "view_direction": [1.0, 0.0, 0.0],
        "up": [0.0, 0.0, 1.0],
    },
    "SY": {
        "view_direction": [1.0, 1.0, 1.0],
        "up": [0.0, 0.0, 1.0],
    },
}


def _json_safe(value: Any) -> Any:
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (np.integer, np.floating)):
        return value.item()
    if isinstance(value, Mapping):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _deep_merge(base: Dict[str, Any], override: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    merged = copy.deepcopy(base)
    if not override:
        return merged
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def workspace_root(package_dir: Optional[str] = None, *, migrate: bool = True) -> str:
    """Parent of ``package_dir``.

    In a source checkout this is the repository (or the package directory
    when called with no argument from this module). In a wheel the parent
    is site-packages, and the returned directory is the per-user data
    directory instead. Nothing is written into the install tree.

    The default call first copies legacy install state into the user
    directory. ``migrate=False`` only computes the path and creates
    nothing; module-level constants use it at import.
    """

    if package_dir is None:
        package_dir = os.path.dirname(os.path.abspath(__file__))
    candidate = os.path.dirname(os.path.abspath(package_dir))
    from ..distribution.paths import state_root_for

    return state_root_for(candidate, migrate=migrate)


def default_preset_path(root_dir: Optional[str] = None) -> str:
    """Write location of the default preset: ``<root>/.local/crystal_view_preset.json``.

    This neither migrates nor creates anything. Without ``root_dir`` an
    installed wheel resolves to the user data directory, never to
    site-packages. Read through ``preset_read_path`` to pick up a legacy
    site-packages preset that has not been copied yet.
    """

    root = workspace_root(migrate=False) if root_dir is None else root_dir
    return os.path.join(root, LOCAL_STATE_DIRNAME, LOCAL_PRESET_FILENAME)


def preset_read_path(path: Optional[str]) -> Optional[str]:
    """File to read for the preset whose write location is ``path``.

    That is ``path`` when it exists. Otherwise, when ``path`` is the
    default preset in an installed wheel's user data directory and the
    legacy migration has not finished, it is the legacy site-packages
    preset. ``save_preset`` keeps writing ``path`` and refuses the legacy
    file.
    """

    if not path or os.path.isfile(path):
        return path
    from ..distribution.paths import fallback_preset_for

    legacy = fallback_preset_for(path)
    if legacy and os.path.isfile(legacy):
        return legacy
    return path


def _resolve_catalog_entry(base_dir: str, entry: Dict[str, Any]) -> Optional[Dict[str, str]]:
    cif_path = entry.get("cif_path")
    if not cif_path:
        return None
    resolved_path = cif_path if os.path.isabs(cif_path) else os.path.normpath(os.path.join(base_dir, cif_path))
    if not os.path.exists(resolved_path):
        return None
    title = str(entry.get("title") or os.path.splitext(os.path.basename(resolved_path))[0])
    return {
        "title": title,
        "cif_path": resolved_path,
    }


def _load_local_catalog(root: str) -> Dict[str, Dict[str, str]]:
    catalog: Dict[str, Dict[str, str]] = {}
    for relative_path in LOCAL_CATALOG_FILENAMES:
        config_path = os.path.join(root, relative_path)
        if not os.path.exists(config_path):
            continue
        with open(config_path, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
        raw_entries = raw.get("structures", raw) if isinstance(raw, dict) else {}
        if not isinstance(raw_entries, dict):
            continue
        for name, entry in raw_entries.items():
            if not isinstance(entry, dict):
                continue
            resolved = _resolve_catalog_entry(os.path.dirname(config_path), entry)
            if resolved:
                catalog[str(name)] = resolved
    return catalog


def get_default_catalog(root_dir: Optional[str] = None) -> Dict[str, Dict[str, str]]:
    explicit = root_dir is not None
    root = workspace_root() if root_dir is None else root_dir
    catalog = _load_local_catalog(root)
    from ..distribution.paths import fallback_catalog_roots

    for extra in fallback_catalog_roots(root):
        for name, entry in _load_local_catalog(extra).items():
            catalog.setdefault(name, entry)
    for name, entry in DEFAULT_CATALOG.items():
        if name in catalog:
            continue
        cif_path = os.path.normpath(os.path.join(root, entry["relative_cif"]))
        if not os.path.exists(cif_path):
            continue
        catalog[name] = {
            "title": entry["title"],
            "cif_path": cif_path,
        }
    from ..distribution.examples import (
        BUNDLED_EXAMPLE_KEY,
        bundled_catalog_entry,
        bundled_example_applies,
    )

    if bundled_example_applies(root, explicit=explicit):
        bundled = bundled_catalog_entry()
        if bundled and BUNDLED_EXAMPLE_KEY not in catalog:
            catalog[BUNDLED_EXAMPLE_KEY] = bundled
    return catalog


def default_preset() -> Dict[str, Any]:
    return {
        "version": 1,
        "style": copy.deepcopy(DEFAULT_STYLE),
        "structures": copy.deepcopy(DEFAULT_STRUCTURE_PRESETS),
    }


def load_preset(path: Optional[str]) -> Dict[str, Any]:
    if not path:
        return default_preset()
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    with open(path, "r", encoding="utf-8") as handle:
        raw = json.load(handle)
    return _deep_merge(default_preset(), raw)


# ``os.replace`` onto a file another process has open fails on Windows with
# a sharing violation. An indexer or reader usually lets go quickly, so
# the replace is retried a few times with a growing pause before failing.
_REPLACE_ATTEMPTS = 6
_REPLACE_PAUSE_S = 0.05
# Same flags as ``tempfile.mkstemp``, but the file is created with the
# default ``0o666 & ~umask`` that ``open(path, "w")`` uses, not 0600.
_TEMP_FLAGS = (
    os.O_WRONLY | os.O_CREAT | os.O_EXCL
    | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOINHERIT", 0) | getattr(os, "O_CLOEXEC", 0)
)
_NEW_FILE_MODE = 0o666


def _replace_with_retry(source: str, target: str) -> None:
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt + 1 >= _REPLACE_ATTEMPTS:
                raise
            time.sleep(_REPLACE_PAUSE_S * (attempt + 1))


def _fsync_directory(directory: str) -> None:
    """Persist the rename where the platform can ``fsync`` a directory."""
    flag = getattr(os, "O_DIRECTORY", None)
    if flag is None:
        # Windows has no directory descriptor to flush.
        return
    try:
        descriptor = os.open(directory, os.O_RDONLY | flag)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)


def replace_json_file(path: str, payload: Any) -> None:
    """Replace a JSON file without exposing a partial document.

    The temporary file is flushed and ``fsync``ed in the destination
    directory, then ``os.replace`` installs it and the directory is synced
    where supported. A failed dump leaves the previous file in place. An
    existing file keeps its permission bits; a new file gets the same mode
    a plain ``open(path, "w")`` would give it. This uses the portable ``os``
    calls, not a POSIX-only lock.
    """
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    try:
        mode = stat.S_IMODE(os.stat(path).st_mode)
    except OSError:
        mode = None
    temporary = os.path.join(directory, f".atomaestro-{secrets.token_hex(8)}.tmp")
    descriptor = os.open(temporary, _TEMP_FLAGS, _NEW_FILE_MODE)
    installed = False
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(_json_safe(payload), handle, indent=2, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        if mode is not None:
            os.chmod(temporary, mode)
        _replace_with_retry(temporary, path)
        installed = True
    finally:
        if not installed:
            try:
                os.remove(temporary)
            except OSError:
                pass
    _fsync_directory(directory)


def save_preset(path: str, preset: Dict[str, Any]) -> None:
    from ..distribution.paths import assert_outside_install_tree

    assert_outside_install_tree(path)
    replace_json_file(path, preset)


def scene_from_camera(position: Iterable[float], focal_point: Iterable[float], up: Iterable[float]):
    position = np.array(position, dtype=float)
    focal_point = np.array(focal_point, dtype=float)
    up = np.array(up, dtype=float)
    view_dir = position - focal_point
    if np.linalg.norm(view_dir) < 1e-8:
        view_dir = np.array([0.0, 0.0, 1.0], dtype=float)
    view_dir /= np.linalg.norm(view_dir)
    if np.linalg.norm(up) < 1e-8:
        up = np.array([0.0, 1.0, 0.0], dtype=float)
    up /= np.linalg.norm(up)
    return view_dir, up


def resolved_show_hydrogen(
    entry: Optional[Dict[str, Any]],
    style: Optional[Dict[str, Any]],
    override: bool | None = None,
) -> bool:
    """Whether existing hydrogen atoms are drawn.

    An explicit override wins. A structure entry's top-level
    ``show_hydrogen`` then wins over every style key, including a
    conflicting ``entry["style"]["show_hydrogen"]``. The merged style is
    used only when the entry omits the key. A missing key shows hydrogen
    atoms already present in the input. This does not add atoms.
    """
    if override is not None:
        return bool(override)
    if isinstance(entry, dict) and "show_hydrogen" in entry:
        return bool(entry["show_hydrogen"])
    if isinstance(style, dict) and "show_hydrogen" in style:
        return bool(style["show_hydrogen"])
    return True


def scene_to_preset_entry(scene: Dict[str, Any], camera=None, style=None) -> Dict[str, Any]:
    entry = {
        "camera": _json_safe(camera or scene.get("camera", {})),
        "show_hydrogen": bool(scene.get("show_hydrogen", True)),
    }
    if style:
        entry["style"] = _json_safe(style)
    return entry


def json_safe(value: Any) -> Any:
    return _json_safe(value)


def deep_merge(base: Dict[str, Any], override: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    return _deep_merge(base, override)
