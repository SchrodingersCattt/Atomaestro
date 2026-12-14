"""On-demand source frames for one multi-frame viewer input.

A source frame is one stored structure of the input file: a trajectory
frame (XYZ/extxyz, ASE ``.traj``, LAMMPS text dump) or a Mercury ``.mryx``
document structure. It is not a Plotly animation frame and not a camera
frame.

``SourceFrames`` parses one frame at a time through the unified loader and
keeps a small least-recently-used set of frame indices. Each loaded frame
becomes an ordinary ``LoadedCrystal`` registered under its own structure
name, so scene state, render caches and journals treat a frame change as a
structure change. This module has no Dash imports.
"""

from __future__ import annotations

import copy
import math
import operator
import threading
from collections import OrderedDict
from collections.abc import Mapping
from pathlib import Path
from typing import Any

# Frame indices kept loaded per source besides the frames open scenes show.
# A larger value makes scrubbing back cheaper and costs one bundle per frame.
SOURCE_FRAME_CACHE_LIMIT = 4

# Intent type accepted by ``POST /api/v2/intent`` and WebSocket intents.
SOURCE_FRAME_INTENT = "set_source_frame"

# Formats whose frames are document entries rather than a time series.
DOCUMENT_FORMATS = frozenset({"mryx"})

# Scene state that describes how the scene is drawn rather than which atoms
# it shows. A frame change carries these values to the new frame. Selection,
# paint overrides on source atoms, the analysed fragment, analysis results,
# disorder replicas and manual overlay placements belong to one frame and
# start from the new frame's defaults.
FRAME_INVARIANT_STATE_KEYS = (
    "atom_scale",
    "bond_radius",
    "minor_opacity",
    "fade_periodic_bonds",
    "periodic_bond_opacity",
    "axis_scale",
    "cutoff",
    "material",
    "style",
    "disorder",
    "ortep_mode",
    "label_mode",
    "display_options",
    "display_mode",
    "transforms",
    "atom_groups",
    "bond_groups",
    "atom_property_color",
    "topology_enabled",
    "topology_hull_color",
    "topology_species_keys",
    "polyhedron_specs",
    "disorder_resolve",
    "bfdh_morphology_color",
    "fast_rendering",
    "projection",
    "camera",
)


def _frame_index(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("frame index must be an integer")
    try:
        return operator.index(value)
    except TypeError:
        pass
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("+-").isdigit():
        return int(value.strip())
    raise ValueError("frame index must be an integer")


class SourceFrames:
    """Selectable frames of one input file, parsed when first shown."""

    def __init__(
        self,
        *,
        path: str | Path,
        input_format: str | None,
        total: int,
        base_name: str,
        title: str | None = None,
        type_map: list[str] | None = None,
        property_manifest: Any = None,
        cache_limit: int = SOURCE_FRAME_CACHE_LIMIT,
    ) -> None:
        total = int(total)
        if total < 2:
            raise ValueError("a selectable source needs at least two frames")
        cache_limit = int(cache_limit)
        if cache_limit < 1:
            raise ValueError("cache_limit must be at least 1")
        self.path = Path(path)
        # ``ase-auto`` is the loader's report for an unnamed ASE format.
        # Passing it back would name a format ASE does not know.
        fmt = str(input_format or "").strip().lower()
        self.input_format = None if fmt in {"", "auto", "ase-auto"} else fmt
        self.total = total
        self.base_name = str(base_name)
        self.title = str(title or base_name)
        self.type_map = list(type_map) if type_map else None
        self.property_manifest = property_manifest
        self.cache_limit = cache_limit
        self.kind = "document" if self.input_format in DOCUMENT_FORMATS else "trajectory"
        self.loads = 0
        self._names: dict[int, str] = {}
        self._pinned: set[int] = set()
        self._recent: OrderedDict[int, None] = OrderedDict()
        self._load_lock = threading.Lock()

    # ---- indices -------------------------------------------------------
    def resolve(self, value: Any) -> int:
        """Return a source index; negative values count from the end."""
        index = _frame_index(value)
        resolved = index + self.total if index < 0 else index
        if not 0 <= resolved < self.total:
            raise ValueError(f"frame {index} is out of range for {self.total} frame(s)")
        return resolved

    def resolve_step(self, current: int, step: Any) -> int:
        """Return ``current + step``; a step past either end is an error."""
        target = int(current) + _frame_index(step)
        if not 0 <= target < self.total:
            raise ValueError(f"frame {target} is out of range for {self.total} frame(s)")
        return target

    # ---- names and recency ------------------------------------------------
    def structure_name(self, index: int) -> str:
        return self._names.get(int(index)) or f"{self.base_name}~frame{int(index)}"

    def assign_name(self, index: int, name: str) -> None:
        """Use ``name`` for frame ``index`` (another structure owns the default)."""
        self._names[int(index)] = str(name)

    def adopt(self, index: int, name: str) -> None:
        """Record the bundle the source was opened with as frame ``index``.

        That structure keeps its name and is never evicted, because the
        upload manifest or the command line refers to it.
        """
        self.assign_name(index, name)
        self._pinned.add(int(index))
        self.touch(index)

    def touch(self, index: int) -> None:
        self._recent[int(index)] = None
        self._recent.move_to_end(int(index))

    def evictable(self, in_use: set[str]) -> list[str]:
        """Forget frames past the cache limit that no scene shows.

        Returns their structure names. The caller holds the backend lock.
        """
        recent = list(self._recent)
        retained = set(recent[-self.cache_limit:]) | self._pinned
        dropped: list[str] = []
        for index in recent:
            name = self.structure_name(index)
            if index in retained or name in in_use:
                continue
            del self._recent[index]
            dropped.append(name)
        return dropped

    # ---- loading -----------------------------------------------------------
    def loading(self):
        """Serialize parsing so two requests do not load one frame twice."""
        return self._load_lock

    def load(self, index: int):
        """Parse and canonicalise frame ``index`` only.

        Text trajectories are read sequentially up to that frame and the
        reader stops there. Earlier frames are discarded as they are read.
        Mercury documents are parsed whole by MolCrysKit; see docs/mryx.md.
        """
        from ..loader import structure_input as source_input

        index = int(index)
        frames = source_input.iter_atomistic_frames(
            self.path,
            input_format=self.input_format,
            type_map=self.type_map,
            frame_indices=[index],
        )
        try:
            frame, input_format = next(frames)
        finally:
            frames.close()
        selected = source_input.canonicalise_atomistic_frame(
            frame, path=self.path, input_format=input_format
        )
        loaded = source_input.StructureInput(
            self.path, input_format, (selected,), self.total, self.property_manifest
        )
        bundle = selected.bundle
        name = self.structure_name(index)
        bundle.name = name
        bundle.title = self.title
        scene = getattr(bundle, "scene", None)
        if isinstance(scene, dict):
            scene["name"] = name
            scene["title"] = self.title
            if self.kind == "document":
                # Keep the provenance a first-structure upload shows.
                scene["source_structure_count"] = self.total
                mryx = (getattr(bundle, "frame_info", None) or {}).get("mryx")
                if isinstance(mryx, Mapping) and "input_diagnostics" not in scene:
                    scene["input_diagnostics"] = list(mryx.get("diagnostics") or [])
        bundle._property_structure_input = loaded
        bundle._property_manifest = self.property_manifest
        bundle._source_frames = self
        self.loads += 1
        return bundle


def _finite_number(value: Any) -> int | float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return int(number) if number.is_integer() else number


def physical_time(info: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Physical time recorded in the frame's own metadata, if any.

    Only ``time_fs``, ``time_ps`` and ``time_ns`` count. A step count or
    a document index is never turned into a time.
    """
    from ..render.animation_time import resolve_animation_times

    frame = {"frame_info": dict(info or {})}
    try:
        series = resolve_animation_times([frame], {"display_unit": "fs"})
        if not series.source.startswith("frame_info.time_"):
            return None
        unit = series.source.rsplit("_", 1)[-1]
        if unit != "fs":
            series = resolve_animation_times([frame], {"display_unit": unit})
    except (TypeError, ValueError):
        return None
    return {
        "value": float(series.values[0]),
        "unit": unit,
        "label": series.labels[0],
        "source": series.source,
    }


def frame_metadata(info: Mapping[str, Any] | None) -> dict[str, Any]:
    """Time and step metadata the source frame itself carries."""
    info = info or {}
    return {
        "time": physical_time(info),
        "step": _finite_number(info.get("timestep")),
    }


def carried_display_state(state: Mapping[str, Any]) -> dict[str, Any]:
    """Frame-invariant drawing state to keep across a frame change."""
    return {
        key: copy.deepcopy(state[key])
        for key in FRAME_INVARIANT_STATE_KEYS
        if key in state
    }


__all__ = [
    "DOCUMENT_FORMATS",
    "FRAME_INVARIANT_STATE_KEYS",
    "SOURCE_FRAME_CACHE_LIMIT",
    "SOURCE_FRAME_INTENT",
    "SourceFrames",
    "carried_display_state",
    "frame_metadata",
    "physical_time",
]
