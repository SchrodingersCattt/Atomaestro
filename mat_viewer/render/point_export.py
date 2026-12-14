"""Compact interactive views of prepared Cartesian sites.

Use one marker trace for large, directly selectable site sets. Connectivity
and source identities come from the caller. No periodic copies or bonds
are inferred from the positions.
"""

from __future__ import annotations

from html import escape
from itertools import product
import math
import re
from typing import Any, Sequence

import numpy as np

from ..config import atom_radius, element_color
from .html_export import STYLE_SCHEMA, export_payload


def _lines(segments, role, color, width):
    coords = [
        [coord for a, b in segments for coord in (float(a[i]), float(b[i]), None)]
        for i in range(3)
    ]
    return dict(
        type="scatter3d",
        mode="lines",
        x=coords[0],
        y=coords[1],
        z=coords[2],
        line=dict(width=width, color=color),
        hoverinfo="skip",
        meta={"mv_role": role, "mv_id": "mv:" + role},
    )


def _index(value: int) -> int:
    if type(value) is not int or value < 0 or value >= 2**53:
        raise ValueError("expected a nonnegative JavaScript-safe integer")
    return value


def point_payload(
    symbols: Sequence[str],
    positions: Sequence[Sequence[float]],
    *,
    labels: Sequence[str] | None = None,
    atom_indices: Sequence[int] | None = None,
    bonds: Sequence[Sequence[int]] = (),
    cell: Sequence[Sequence[float]] | None = None,
    marker_scale: float = 45.0,
    bond_color: str = "#9baab6",
    cell_color: str = "#648398",
    background: str = "#ffffff",
    eye: tuple[float, float, float] = (1.2, 1.5, 0.9),
) -> dict[str, Any]:
    """Return a MatterVis export with source-indexed markers in Å.

    Bond pairs index the displayed array. The optional source indices
    refer to the original structure, including any caller-side subset.
    Cell basis vectors are rows and start at Cartesian zero.
    """
    count = len(symbols)
    xyz = np.asarray(positions, dtype=float)
    if not count or xyz.shape != (count, 3) or not np.isfinite(xyz).all():
        raise ValueError("expected one finite Cartesian triple per symbol")
    if not math.isfinite(marker_scale) or marker_scale <= 0:
        raise ValueError("marker_scale must be positive and finite")
    if any(not re.fullmatch(r"[A-Z][a-z]?", symbol) for symbol in symbols):
        raise ValueError("invalid element symbol")
    if atom_indices is None:
        atom_indices = range(count)
    if labels is None:
        labels = [f"{s} {i + 1}" for s, i in zip(symbols, atom_indices)]
    if len(labels) != count or len(atom_indices) != count:
        raise ValueError("expected one label and source index per site")
    data = []
    bounds = xyz
    if cell is not None:
        basis = np.asarray(cell, dtype=float)
        if basis.shape != (3, 3) or not np.isfinite(basis).all():
            raise ValueError("expected three finite cell vectors")
        corners = np.array(list(product((0, 1), repeat=3))) @ basis
        bounds = np.vstack([bounds, corners])
        edges = [
            (corners[i], corners[i ^ bit])
            for i in range(8)
            for bit in (1, 2, 4)
            if not (i & bit)
        ]
        data.append(_lines(edges, "unit_cell", cell_color, 2))
    if len(bonds):
        pairs = [(_index(a), _index(b)) for a, b in bonds]
        if any(max(pair) >= count for pair in pairs):
            raise ValueError("bond index out of range")
        data.append(_lines([(xyz[a], xyz[b]) for a, b in pairs], "bond", bond_color, 3))
    records = [
        [
            "atom",
            i,
            escape(labels[i]),
            s,
            0,
            "",
            f"mv:atom:{i}",
            _index(atom_indices[i]),
        ]
        for i, s in enumerate(symbols)
    ]
    data.append(
        dict(
            type="scatter3d",
            mode="markers",
            x=xyz[:, 0].tolist(),
            y=xyz[:, 1].tolist(),
            z=xyz[:, 2].tolist(),
            marker=dict(
                color=[element_color(s) for s in symbols],
                size=[marker_scale * atom_radius(s) for s in symbols],
                line=dict(width=0.6, color="#526476"),
            ),
            meta={"mv_role": "atom"},
            customdata=records,
            hovertemplate="%{customdata[2]} · %{x:.3f}, %{y:.3f}, %{z:.3f} Å<extra></extra>",
        )
    )
    center = (bounds.min(axis=0) + bounds.max(axis=0)) / 2
    half = max(1.0, float(np.ptp(bounds, axis=0).max()) * 0.55)
    axes = {
        dim + "axis": dict(
            visible=False, autorange=False, range=[float(c - half), float(c + half)]
        )
        for dim, c in zip("xyz", center)
    }
    # Plotly supports distance zoom via camera.eye in perspective mode.
    camera = dict(up=dict(x=0, y=0, z=1), projection=dict(type="perspective"))
    if len(eye) != 3:
        raise ValueError("eye requires three coordinates")
    camera["eye"] = dict(zip("xyz", map(float, eye)))
    layout = dict(
        scene=dict(**axes, camera=camera, aspectmode="cube", dragmode="orbit"),
        showlegend=False,
        paper_bgcolor=background,
        margin=dict(l=0, r=0, t=0, b=0),
        meta=dict(
            mattervis_style=dict(
                schema=STYLE_SCHEMA, representation="points", background=background
            )
        ),
    )
    return export_payload({"data": data, "layout": layout})
