"""Read-only point and bond view using the canonical scene and display selection.

The loader owns symmetry expansion. The publication scene completes finite
fragments touching the cell and bounds the representation of periodic networks.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .point_export import point_payload, _lines
from .publication_assets import materialise_asset_scene
from .style.core import _atom_effective_opacity
from ..style.disorder import bond_effective_opacity


def structure_preview(
    path: str | Path,
    *,
    frame: int = 0,
    input_format: str | None = None,
    type_map: Iterable[str] | None = None,
    marker_scale: float = 28.0,
    bond_color: str = "#8a98a7",
    show_cell: bool | None = None,
) -> dict[str, Any]:
    """Return a portable MatterVis payload with per-image source identities."""
    from ..agent import load_structure

    loaded = load_structure(
        path, frame=frame, input_format=input_format, type_map=type_map
    )
    entry = loaded.frames[0]
    bundle = entry.bundle
    # A finite non-periodic file gets a synthetic display box from the loader.
    # Never show that box as a crystallographic unit cell.
    periodic = loaded.input_format in {
        "cif",
        "vasp",
        "lammps-data",
        "lammps-dump-text",
        "native",
    }
    if "pbc" in bundle.frame_info:
        periodic = bool(np.any(bundle.frame_info["pbc"]))
    scene = materialise_asset_scene(
        loaded,
        view={"display": "unit_cell"},
        fractional_bounds=([0, 0, 0], [1, 1, 1]) if periodic else None,
        complete_molecules=True,
    )
    atoms = scene["atoms"]
    if not atoms:
        raise ValueError("No visible sites")
    style = {**scene.get("style", {}), "disorder": "opacity"}
    groups = defaultdict(list)
    labels = []
    sites = []
    for i, a in enumerate(atoms):
        alpha = float(_atom_effective_opacity(a, style))
        groups[alpha].append(i)
        source = int(a.get("_source_index", i))
        sym = int(a.get("_symop_index") or 0)
        shift = [int(v) for v in a.get("_image_shift", (0, 0, 0))]
        occupancy = float(a.get("occ", 1.0))
        label = str(a.get("_asym_label") or a["label"])
        labels.append(
            f"{label} · occupancy {occupancy:g} · symmetry #{sym + 1} · image {shift}"
        )
        sites.append(
            dict(
                index=i,
                source=source,
                label=label,
                symmetry=sym,
                image=shift,
                occupancy=occupancy,
                opacity=alpha,
                element=a["elem"],
                position=np.asarray(a["cart"], dtype=float).tolist(),
            )
        )
    payload = point_payload(
        [a["elem"] for a in atoms],
        [a["cart"] for a in atoms],
        labels=labels,
        marker_scale=marker_scale,
        cell=np.asarray(scene["M"]).T.tolist()
        if (periodic if show_cell is None else show_cell)
        else None,
    )
    traces = payload["figure"]["data"]
    base = traces.pop()
    segments = defaultdict(list)
    for b in scene["bonds"]:
        opacity = bond_effective_opacity(
            b, style, atom_i=atoms[b["i"]], atom_j=atoms[b["j"]]
        )
        segments[float(opacity)].append((b["start"], b["end"]))
    for alpha, lines in segments.items():
        traces.append(dict(_lines(lines, "bond", bond_color, 3), opacity=alpha))
    # Scatter3d opacity is trace-wide. Split by opacity without losing the
    # original display index in customdata when a group is reordered.
    for alpha, indices in groups.items():
        part = {**base, "marker": dict(base["marker"])}
        for field in ("x", "y", "z", "customdata"):
            part[field] = [base[field][i] for i in indices]
        for field in ("size", "color"):
            part["marker"][field] = [base["marker"][field][i] for i in indices]
        part["marker"]["opacity"] = alpha
        traces.append(part)
    payload["structure"] = dict(
        format=loaded.input_format,
        frame=entry.index,
        sites=sites,
        bonds=sum(map(len, segments.values())),
        warnings=scene.get("asset_warnings", []),
    )
    return payload
