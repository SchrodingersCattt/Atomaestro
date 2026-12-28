"""One interactive HTML page for many structures.

``compact_scene`` keeps what an atom-and-bond drawing needs from a
:class:`~mat_viewer.render.contracts.RenderPlan`: centres, radii, palette
indices, cell lines and the fitted camera. ``assets/structure_board.js``
ray-casts them, so the page holds no triangle mesh and no Plotly.js. A
structure takes kilobytes instead of tens of megabytes, and every card on the
page can be rotated.

The plan needs only its analytic sphere and cylinder records. Compile it with
:data:`BOARD_SPHERE_DETAIL` and :data:`BOARD_CYLINDER_SIDES` to skip the
tessellation that is never drawn here.

Polyhedra, isosurfaces, ellipsoids, labels and overlays are not drawn.
``compact_scene`` counts them under ``omitted`` so a caller can report them.
"""

from __future__ import annotations

import base64
import json
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from html import escape
from pathlib import Path
from typing import Any

import numpy as np

from .contracts import LinePrimitive, RenderPlan, TriangleMeshPrimitive
from .html_export import _asset
from .periodic_fade import PERIODIC_FADE_RAMP

SCENE_SCHEMA = "atomaestro.compact-scene/v1"
BOARD_SPHERE_DETAIL = (2, 3)
BOARD_CYLINDER_SIDES = 3
BOARD_SHADINGS = ("smooth", "flat")
_INT16_SPAN = 65534
_INT16_OFFSET = 32767
_MERGE_DECIMALS = 4
_SPLIT, _BLEND = 0, 1


@dataclass(frozen=True, slots=True)
class BoardEntry:
    """One card: a compact scene, its title and optional caption fields."""

    title: str
    scene: Mapping[str, Any]
    caption: str = ""
    fields: Mapping[str, str] = field(default_factory=dict)


def _hex(rgba: Iterable[float]) -> str:
    return "".join(f"{round(float(value) * 255):02x}" for value in rgba)


def _base64(values: np.ndarray) -> str:
    return base64.b64encode(values.tobytes()).decode("ascii")


def _rounded(values: Iterable[float]) -> list[float]:
    return [round(float(value), 5) for value in values]


class _Table(dict):
    """Give each distinct value a stable index that fits one byte."""

    def index(self, value: Any) -> int:
        position = self.setdefault(value, len(self))
        if position > 255:
            raise ValueError("a compact scene holds at most 256 distinct colours or radii")
        return position


def _bond_halves(cylinders: Mapping[str, dict[str, tuple]]) -> Iterable[tuple]:
    """Join the two coloured halves of a bond; keep single cylinders as they are."""

    for halves in cylinders.values():
        if set(halves) == {"a", "b"}:
            first, second = halves["a"], halves["b"]
            yield first[0], second[1], first[2], second[3], first[4], _SPLIT
        else:
            for start, end, colour_a, colour_b, radius in halves.values():
                yield start, end, colour_a, colour_b, radius, (
                    _BLEND if colour_a != colour_b else _SPLIT
                )


def compact_scene(plan: RenderPlan) -> dict[str, Any]:
    """Return the JSON-ready atoms, bonds and lines of an orthographic plan."""

    camera = plan.camera
    if camera.projection != "orthographic":
        raise ValueError("a structure board needs an orthographic camera")

    palette, radii = _Table(), _Table()
    atoms: list[tuple] = []
    cylinders: dict[str, dict[str, tuple]] = {}
    lines: list[LinePrimitive] = []
    omitted: Counter[str] = Counter()
    for primitive in plan.primitives:
        metadata = primitive.metadata
        shape = (
            metadata.get("_raster_shape")
            if isinstance(primitive, TriangleMeshPrimitive)
            else None
        )
        if shape == "sphere":
            atoms.append((
                metadata["_raster_center"],
                palette.index(_hex(primitive.rgba)),
                radii.index(round(float(metadata["_raster_radius"]), 4)),
            ))
        elif shape == "cylinder":
            ramp = metadata.get(PERIODIC_FADE_RAMP)
            ends = ramp if ramp is not None else (primitive.rgba[3],) * 2
            colours = [palette.index(_hex((*primitive.rgba[:3], alpha))) for alpha in ends]
            key, half = str(primitive.semantic_id), ""
            if key.endswith((":a", ":b")):
                key, half = key[:-2], key[-1]
            cylinders.setdefault(key, {})[half] = (
                metadata["_raster_start"],
                metadata["_raster_end"],
                *colours,
                radii.index(round(float(metadata["_raster_radius"]), 4)),
            )
        elif isinstance(primitive, LinePrimitive):
            lines.append(primitive)
        else:
            omitted[str(metadata.get("kind") or type(primitive).__name__)] += 1

    points = [np.asarray(atom[0], dtype=float) for atom in atoms]
    known: dict[tuple, int] = {}
    for index, value in enumerate(points):
        known.setdefault(tuple(np.round(value, _MERGE_DECIMALS)), index)

    def point(value: Any) -> int:
        array = np.asarray(value, dtype=float)
        key = tuple(np.round(array, _MERGE_DECIMALS))
        if key not in known:
            known[key] = len(points)
            points.append(array)
        return known[key]

    bonds = [
        (point(start), point(end), colour_a, colour_b, radius, blend)
        for start, end, colour_a, colour_b, radius, blend in _bond_halves(cylinders)
    ]
    segments = [np.asarray(line.segments, dtype=float).reshape(-1, 3) for line in lines]
    everything = np.vstack([np.reshape(points, (-1, 3)), *segments])
    if not len(everything):
        raise ValueError("the plan has no atoms, bonds or lines to draw")
    low, high = everything.min(axis=0), everything.max(axis=0)
    step = max(float((high - low).max()) / _INT16_SPAN, 1e-6)

    def quantized(values: Any) -> str:
        array = np.asarray(values, dtype=float).reshape(-1, 3)
        return _base64((np.round((array - low) / step) - _INT16_OFFSET).astype("<i2"))

    by_colour: dict[str, list[np.ndarray]] = {}
    for line, values in zip(lines, segments):
        by_colour.setdefault(_hex(line.rgba), []).append(values)
    wide = len(points) > 65535
    direction = np.subtract(camera.position, camera.target)
    return {
        "schema": SCENE_SCHEMA,
        "origin": [float(value) for value in low],
        "step": step,
        "points": quantized(points),
        "atom_count": len(atoms),
        "atoms": _base64(np.array([atom[1:] for atom in atoms], np.uint8).reshape(-1, 2)),
        "bond_count": len(bonds),
        "bond_ends": _base64(
            np.array([bond[:2] for bond in bonds], "<u4" if wide else "<u2").reshape(-1, 2)
        ),
        "wide_index": wide,
        "bond_looks": _base64(np.array([bond[2:] for bond in bonds], np.uint8).reshape(-1, 4)),
        "palette": list(palette),
        "radii": list(radii),
        "lines": [
            {"colour": colour, "points": quantized(np.vstack(values))}
            for colour, values in by_colour.items()
        ],
        "camera": {
            "target": _rounded(camera.target),
            "direction": _rounded(direction / np.linalg.norm(direction)),
            "up": _rounded(camera.up),
            "half_height": round(float(camera.ortho_scale), 5),
            "width": plan.width,
            "height": plan.height,
        },
        "background": _hex(plan.background[:3]),
        "omitted": dict(omitted),
    }


_STYLE = """
:root{color-scheme:light;--ink:#1d2530;--soft:#5d6875;--line:#d9dee5;--tint:#f4f6f9;--accent:#1f5f99}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 system-ui,sans-serif;color:var(--ink);background:var(--tint)}
header{position:sticky;top:0;z-index:1;display:flex;flex-wrap:wrap;gap:10px 16px;align-items:center;
padding:12px 20px;background:#fff;border-bottom:1px solid var(--line)}
h1{font-size:19px;margin:0 auto 0 0}input,button{font:inherit;color:inherit;border:1px solid var(--line);
border-radius:6px;background:#fff;padding:5px 11px}button{cursor:pointer}
button[aria-pressed=true]{background:var(--accent);border-color:var(--accent);color:#fff}
:focus-visible{outline:2px solid var(--accent);outline-offset:1px}
main{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,270px),1fr));gap:14px;padding:18px 20px}
article{background:#fff;border:1px solid var(--line);border-radius:9px;overflow:hidden}
canvas{display:block;width:100%;aspect-ratio:5/4;cursor:grab;touch-action:pan-y}canvas:active{cursor:grabbing}
article h2,dialog h2{font-size:15px;margin:0;overflow-wrap:anywhere}article div{padding:9px 13px 12px}
p{margin:2px 0 0;color:var(--soft)}
dialog{width:min(1100px,94vw);max-height:94vh;padding:0;border:0;border-radius:11px;color:inherit}
dialog::backdrop{background:#10182499}dialog canvas{aspect-ratio:auto;height:min(70vh,640px);touch-action:none}
dialog section{padding:14px 20px 18px;border-top:1px solid var(--line)}
dialog .bar{display:flex;gap:8px;align-items:center;margin-bottom:6px}dialog .bar h2{margin-right:auto}
dl{display:grid;grid-template-columns:max-content 1fr;gap:2px 16px;margin:8px 0 0}dt{color:var(--soft)}dd{margin:0;overflow-wrap:anywhere}
"""

_PAGE_SCRIPT = """
(() => {
  const entries = JSON.parse(document.getElementById("board-data").textContent);
  const make = (tag, text) => { const e = document.createElement(tag); if (text) e.textContent = text; return e; };
  const main = document.querySelector("main"), dialog = document.querySelector("dialog");
  const buttons = [...document.querySelectorAll("button[data-shading]")];
  const live = new Map();
  let flat = document.body.dataset.shading === "flat", large = null;
  const show = (entry) => {
    const canvas = make("canvas");
    dialog.querySelector("canvas").replaceWith(canvas);
    dialog.querySelector("h2").textContent = entry.title;
    dialog.querySelector("p").textContent = entry.caption;
    dialog.querySelector("dl").replaceChildren(...Object.entries(entry.fields).flatMap(
      ([name, value]) => [make("dt", name), make("dd", value)]));
    dialog.showModal();
    large = AtomaestroBoard.mount(canvas, entry.scene, {flat, wheel: true});
  };
  // A card is drawn when it comes near the window, so a long page opens fast.
  const watcher = new IntersectionObserver((seen) => {
    for (const {isIntersecting, target} of seen) {
      if (!isIntersecting) continue;
      watcher.unobserve(target);
      const entry = entries[target.dataset.index];
      live.set(target, AtomaestroBoard.mount(target, entry.scene, {flat, onClick: () => show(entry)}));
    }
  }, {rootMargin: "300px"});
  entries.forEach((entry, index) => {
    const card = make("article"), text = make("div"), canvas = make("canvas");
    canvas.dataset.index = index;
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", entry.title);
    text.append(make("h2", entry.title));
    if (entry.caption) text.append(make("p", entry.caption));
    card.append(canvas, text);
    card.dataset.find = [entry.title, entry.caption, ...Object.values(entry.fields)].join(" ").toLowerCase();
    main.append(card);
    watcher.observe(canvas);
  });
  const shade = (value) => {
    flat = value;
    for (const button of buttons) button.setAttribute("aria-pressed", String((button.dataset.shading === "flat") === flat));
    for (const viewer of live.values()) viewer.setFlat(flat);
    if (large) large.setFlat(flat);
  };
  for (const button of buttons) button.onclick = () => shade(button.dataset.shading === "flat");
  document.querySelector("input").oninput = (event) => {
    const words = event.target.value.toLowerCase().split(/\\s+/).filter(Boolean);
    for (const card of main.children) card.hidden = !words.every((word) => card.dataset.find.includes(word));
  };
  document.getElementById("reset").onclick = () => large.reset();
  document.getElementById("close").onclick = () => dialog.close();
  dialog.onclick = (event) => { if (event.target === dialog) dialog.close(); };
  shade(flat);
})();
"""


def board_html(
    entries: Iterable[BoardEntry],
    *,
    title: str = "Structures",
    shading: str = "smooth",
) -> str:
    """Return one self-contained page. It loads nothing from the network."""

    if shading not in BOARD_SHADINGS:
        raise ValueError(f"shading must be one of {', '.join(BOARD_SHADINGS)}")
    data = [
        {
            "title": entry.title,
            "caption": entry.caption,
            "fields": {str(name): str(value) for name, value in entry.fields.items()},
            "scene": dict(entry.scene),
        }
        for entry in entries
    ]
    if not data:
        raise ValueError("a structure board needs at least one structure")
    # "<" cannot end the script element or open a comment once it is escaped.
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    name = escape(title)
    return (
        "<!doctype html>\n<html><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<title>{name}</title><style>{_STYLE}</style></head>"
        f"<body data-shading=\"{shading}\"><header><h1>{name}</h1>"
        "<input type=\"search\" placeholder=\"Filter\" aria-label=\"Filter\">"
        "<span><button data-shading=\"smooth\">Shaded</button> "
        "<button data-shading=\"flat\">Flat</button></span></header><main></main>"
        "<dialog><canvas></canvas><section><div class=\"bar\"><h2></h2>"
        "<button id=\"reset\">Reset</button><button id=\"close\">Close</button></div>"
        "<p></p><dl></dl></section></dialog>"
        f"<script type=\"application/json\" id=\"board-data\">{payload}</script>"
        f"<script>{_asset('structure_board.js')}</script><script>{_PAGE_SCRIPT}</script>"
        "</body></html>\n"
    )


def write_board(path: str | Path, entries: Iterable[BoardEntry], **options: Any) -> Path:
    """Write :func:`board_html` as UTF-8 and return the path."""

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(board_html(entries, **options), encoding="utf-8")
    return target


__all__ = [
    "BOARD_CYLINDER_SIDES",
    "BOARD_SHADINGS",
    "BOARD_SPHERE_DETAIL",
    "SCENE_SCHEMA",
    "BoardEntry",
    "board_html",
    "compact_scene",
    "write_board",
]
