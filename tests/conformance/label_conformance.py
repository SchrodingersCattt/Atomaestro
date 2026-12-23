"""Atom-label conformance: which backends show the shared label layout.

Same shape as the physical-scale suite: one adapter per backend measures what
the backend produced, shared checks compare it with the shared layout
(``mat_viewer.render.overlay.labels``), and a ledger holds the known gaps.
A gap is a strict xfail: when the backend is fixed the test XPASSes and the
entry must be deleted.

Scene: seven atoms at 20 px/A, one of them completely behind another atom.
The layout shows six labels and hides one, so a backend passes the
``shown`` check only if it draws exactly the shared set (the hidden atom's
label, and the labels of atoms behind opaque geometry, never appear), and
the ``position`` check only if every drawn label sits where the layout put
it.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
import re
import tempfile
from pathlib import Path
from typing import Callable

import numpy as np
import pytest

from mat_viewer.render.contracts import CameraSpec, RenderPlan, TextPrimitive, ViewportPlan
from mat_viewer.render.geometry import sphere_primitive
from mat_viewer.render.overlay.labels import (
    PLOTLY_TEXTPOSITION,
    apply_label_layout,
    label_layout,
    label_text_rgba,
)

from .ledger import EXPECTED_FAILURES, LedgerEntry
from .measure import NotMeasurable

W, H, PPA = 200, 160, 20.0
CHECKS = ("shown", "position")
NO_LABELS = "the backend draws no atom labels"


def _world(x: float, y: float, z: float = 0.0):
    return ((x - W / 2) / PPA, (H / 2 - y) / PPA, z)


def label_scene() -> RenderPlan:
    atoms = [
        (_world(40, 40), 0.35, "C1"), (_world(100, 50), 0.5, "N2"), (_world(160, 40), 0.3, "O3"),
        (_world(60, 110), 0.4, "H4"), (_world(120, 120), 0.5, "C5"), (_world(170, 110), 0.3, "H6"),
        (_world(100, 50, -2.0), 0.3, "Hidden"),  # completely behind N2
    ]
    colour = label_text_rgba((1.0, 1.0, 1.0, 1.0))
    primitives = []
    for index, (position, radius, text) in enumerate(atoms):
        primitives.append(
            sphere_primitive(f"atom:{index}", position, radius, "#808080",
                             lat_steps=5, lon_steps=8,  # coarse: the vector backend's BSP is slow
                             metadata={"kind": "atom", "atom_index": index, "label": text})
        )
        primitives.append(
            TextPrimitive(f"label:{index}", position, text, rgba=colour, offset_px=(5.0, -5.0),
                          depth_test=False, metadata={"kind": "atom_label", "atom_index": index})
        )
    camera = CameraSpec(position=(0.0, 0.0, 20.0), target=(0.0, 0.0, 0.0), up=(0.0, 1.0, 0.0),
                        ortho_scale=H / 2.0 / PPA)
    plan = RenderPlan(width=W, height=H, background=(1.0, 1.0, 1.0, 1.0),
                      viewports=(ViewportPlan("main", camera, tuple(primitives)),),
                      metadata={"scale": 1, "label_placement": "slots"})
    return apply_label_layout(plan)


@dataclass(frozen=True)
class Observation:
    """Where a backend drew each label text.

    ``kind`` says what the numbers are: ``ink`` is the lower-left corner of
    the drawn glyph pixels, ``origin`` the text origin a vector backend
    emits, ``slot`` the compass direction a backend that cannot place by
    pixel was given.
    """

    kind: str
    positions: dict[str, object]
    tolerance_px: float
    reason: str


def _ink_corner(mask: np.ndarray, box, pad: float = 3.0):
    ys, xs = np.nonzero(mask)
    x0, y0, x1, y1 = box
    keep = (xs >= x0 - pad) & (xs <= x1 + pad) & (ys >= y0 - pad) & (ys <= y1 + pad)
    if not keep.any():
        return None
    return (float(xs[keep].min()), float(ys[keep].max() + 1))


def _without_text(plan: RenderPlan) -> RenderPlan:
    from dataclasses import replace

    viewport = plan.viewports[0]
    kept = tuple(p for p in viewport.primitives if not isinstance(p, TextPrimitive))
    return replace(plan, viewports=(replace(viewport, primitives=kept),))


def _ink_observation(render_rgba, plan: RenderPlan, reason: str) -> Observation:
    mask = np.abs(render_rgba(plan) - render_rgba(_without_text(plan))).sum(axis=2) > 150
    layout = label_layout(plan)
    # Every drawn ink pixel must belong to some label box; the hidden label's
    # box is included so that a drawn hidden label shows up as a ``shown`` failure.
    texts = {p.semantic_id: p.text for p in plan.viewports[0].primitives if isinstance(p, TextPrimitive)}
    boxes = {p.text: p.box for p in layout.placed}
    positions: dict[str, object] = {}
    for text, box in boxes.items():
        corner = _ink_corner(mask, box)
        if corner is not None:
            positions[text] = corner
    covered = np.zeros_like(mask)
    for x0, y0, x1, y1 in boxes.values():
        covered[max(int(y0) - 3, 0):int(y1) + 4, max(int(x0) - 3, 0):int(x1) + 4] = True
    if (mask & ~covered).any():
        positions["<stray ink>"] = (0.0, 0.0)
    assert texts  # the scene has labels
    return Observation("ink", positions, 1.5, reason)


def cpu_raster(plan: RenderPlan) -> Observation:
    from mat_viewer.render.cpu.raster import render_rgba

    return _ink_observation(
        lambda p: render_rgba(p).astype(int), plan,
        "glyph pixels are quantised to whole pixels and hinted; the drawn ink starts within 1.4 px of the layout box",
    )


def matplotlib_png(plan: RenderPlan) -> Observation:
    from PIL import Image

    from mat_viewer.render.matplotlib import render

    return _ink_observation(
        lambda p: np.asarray(Image.open(BytesIO(render(p).data)).convert("RGBA")).astype(int), plan,
        "Agg antialiasing and hinting move the ink edge by up to 1.4 px",
    )


def cpu_vector_svg(plan: RenderPlan) -> Observation:
    from mat_viewer.render.cpu.vector import render_vector

    with tempfile.TemporaryDirectory() as directory:
        target = Path(directory) / "labels.svg"
        render_vector(plan, target, format="svg")
        text = target.read_text()
    positions: dict[str, object] = {}
    # matplotlib writes each glyph run as <!-- TEXT --> then a translate(x y) in pt (96 dpi: 0.75 pt/px)
    for match in re.finditer(r"<!-- (.*?) -->\s*<g style=\"fill: [^\"]*\" transform=\"translate\(([-\d.]+) ([-\d.]+)\)", text):
        positions[match.group(1)] = (float(match.group(2)) / 0.75, float(match.group(3)) / 0.75)
    return Observation("origin", positions, 0.5, "text origin written by matplotlib to 6 decimals")


def plotly_plan(plan: RenderPlan) -> Observation:
    from mat_viewer.render.plotly import build_figure

    positions = {
        trace.text[0]: trace.textposition
        for trace in build_figure(plan).data
        if getattr(trace, "mode", None) == "text"
    }
    return Observation("slot", positions, 0.0, "Plotly places 3D text by compass position, not by pixel offset")


def gpu_packets(plan: RenderPlan) -> Observation:
    from mat_viewer.render.gpu_errors import GPUUnsupportedError
    from mat_viewer.render.gpu_packets import lower_plan

    try:
        lower_plan(plan)
    except GPUUnsupportedError as exc:
        raise NotMeasurable(str(exc)) from exc
    return Observation("packets", {}, 0.0, "")


@dataclass(frozen=True)
class LabelBackend:
    backend_id: str
    path: str
    adapter: Callable[[RenderPlan], Observation] | None


LABEL_BACKENDS: tuple[LabelBackend, ...] = (
    LabelBackend("cpu_raster", "render/cpu/raster.py", cpu_raster),
    LabelBackend("cpu_vector_svg", "render/cpu/vector.py (SVG)", cpu_vector_svg),
    LabelBackend("matplotlib", "render/matplotlib.py", matplotlib_png),
    LabelBackend("plotly_plan", "render/plotly.py", plotly_plan),
    LabelBackend("gpu_packets", "render/gpu_packets.py", gpu_packets),
    LabelBackend("cpu_batch", "render/cpu/batch.py + batch_pipeline._atom_label_primitives", None),
    LabelBackend("plotly_legacy", "render/figures.py + legacy/plot_crystal._compute_label_positions (Dash)", None),
    LabelBackend("webgl", "render/webgl.py + render/assets/crystal_gl.js", None),
)
LABEL_BACKENDS_BY_ID = {backend.backend_id: backend for backend in LABEL_BACKENDS}

LABEL_LEDGER: tuple[LedgerEntry, ...] = (
    LedgerEntry("gpu_packets", "*", "GPU MVP raises GPUUnsupportedError for text primitives (gpu_packets.lower_plan), so a plan with labels cannot be drawn on the GPU at all"),
    LedgerEntry("cpu_batch", "*", "the numba batch kernel draws atoms as arrays, not primitives: its labels keep the legacy anchor depth test (culled by the atom's own sphere) and the fixed offset, because the shared layout needs atom geometry"),
    LedgerEntry("plotly_legacy", "*", "the Dash trace path places labels in world space with legacy/plot_crystal._compute_label_positions (reads element symbols); the interactive camera is not known when the scene is built, so the pixel layout cannot be applied"),
    LedgerEntry("webgl", "*", "crystal_gl.js draws no atom text; site labels are only shown in the pick read-out"),
)


def marks_for(backend_id: str, check: str) -> list:
    entries = [e for e in LABEL_LEDGER if e.backend == backend_id and e.check in ("*", check)]
    assert len(entries) <= 1, (backend_id, check)
    if not entries:
        return []
    return [pytest.mark.xfail(strict=True, raises=EXPECTED_FAILURES, reason=f"ledger: {entries[0].reason}")]


@lru_cache(maxsize=None)
def observe(backend_id: str) -> Observation:
    backend = LABEL_BACKENDS_BY_ID[backend_id]
    if backend.adapter is None:
        raise NotMeasurable("no adapter yet")
    return backend.adapter(label_scene())


def check_shown(observation: Observation, plan: RenderPlan) -> None:
    expected = {p.text for p in label_layout(plan).placed}
    assert set(observation.positions) == expected, (
        f"drew {sorted(observation.positions)}; the shared layout shows {sorted(expected)}"
    )


def check_position(observation: Observation, plan: RenderPlan) -> None:
    layout = label_layout(plan)
    for placed in layout.placed:
        got = observation.positions.get(placed.text)
        assert got is not None, f"{placed.text} not drawn"
        if observation.kind == "slot":
            assert got == PLOTLY_TEXTPOSITION[placed.slot], (placed.text, got, placed.slot)
            continue
        want = {"ink": (placed.box[0], placed.box[3]), "origin": placed.origin}[observation.kind]
        error = max(abs(got[0] - want[0]), abs(got[1] - want[1]))
        assert error <= observation.tolerance_px, (
            f"{placed.text}: drawn at {got}, layout {want} ({observation.reason})"
        )
