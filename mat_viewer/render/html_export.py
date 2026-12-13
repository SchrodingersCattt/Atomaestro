"""Interactive HTML products for one Plotly figure.

Two products share this writer:

* a complete document (``full_html=True``) for a supplementary figure,
  a direct open, or an iframe;
* an embeddable fragment (``full_html=False``) for a host page.

The complete document defaults to inlined Plotly.js. A fragment defaults
to shared-script mode so the host loads Plotly.js and
``mattervis-interactive.js`` once. ``cdn`` and ``directory`` are explicit
script modes. A CDN URL is not an offline document.

Both products include the lattice-compass helper and the host API
(``setCamera``, ``setStructure``, ``setStyle``, ``resize``).
"""

from __future__ import annotations

import json
import math
import re
import uuid
from collections.abc import Mapping
from html import escape
from importlib.resources import files
from pathlib import Path
from typing import Any

from .contracts import RenderPlan

EXPORT_SCHEMA = "mattervis.interactive-export/v1"
CAMERA_SCHEMA = "mattervis.plotly-camera/v1"
STYLE_SCHEMA = "mattervis.display-style/v1"
_DIV_ID = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
_STYLE_KEYS = (
    "representation",
    "shading",
    "view",
    "display_mode",
    "ortep_mode",
    "ortep_adp",
)


def _asset(name: str) -> str:
    return (
        files("mat_viewer")
        .joinpath("render", "assets", name)
        .read_text(encoding="utf-8")
    )


def _standalone_compass_script() -> str:
    return _asset("standalone_compass.js")


def interactive_helper_script() -> str:
    """Compass plus host API. Load this once per page of fragments."""

    return _standalone_compass_script() + "\n" + _asset("interactive_host.js")


def resolve_include_plotlyjs(
    *,
    full_html: bool,
    include_plotlyjs: bool | str | None,
) -> bool | str:
    """Map a script request to the value Plotly's HTML writer accepts.

    ``None`` is inline for a complete document and shared
    (``include_plotlyjs=False``) for a fragment.
    """

    if include_plotlyjs is None:
        return bool(full_html)
    aliases: dict[Any, bool | str] = {
        True: True,
        False: False,
        "inline": True,
        "shared": False,
        "cdn": "cdn",
        "directory": "directory",
    }
    try:
        return aliases[include_plotlyjs]
    except KeyError as exc:
        raise ValueError(
            "include_plotlyjs must be True, False, 'inline', 'shared', "
            "'cdn', or 'directory'"
        ) from exc


def _rgba(channels) -> str:
    red, green, blue, alpha = channels
    return (
        f"rgba({round(float(red) * 255)},{round(float(green) * 255)},"
        f"{round(float(blue) * 255)},{float(alpha):.8g})"
    )


def display_style_record(plan: RenderPlan) -> dict[str, Any]:
    """Display semantics already stored on a RenderPlan."""

    metadata = plan.metadata
    record: dict[str, Any] = {
        "schema": STYLE_SCHEMA,
        "background": _rgba(plan.background),
    }
    for key in _STYLE_KEYS:
        value = metadata.get(key)
        if value is not None:
            record[key] = value
    return record


def stamp_display_style(figure: Any, plan: RenderPlan) -> None:
    """Copy display semantics onto ``layout.meta`` without dropping the compass."""

    meta = dict(getattr(figure.layout, "meta", None) or {})
    meta["mattervis_style"] = display_style_record(plan)
    figure.layout.meta = meta


def _figure_json(figure: Any) -> dict[str, Any]:
    if isinstance(figure, Mapping):
        return json.loads(json.dumps(figure))
    import plotly.io as pio

    return json.loads(pio.to_json(figure))


def _xyz(value: Any, name: str) -> dict[str, float]:
    if isinstance(value, Mapping):
        raw = (value.get("x"), value.get("y"), value.get("z"))
    else:
        raw = tuple(value)
    if len(raw) != 3:
        raise ValueError(f"camera {name} must have x, y, and z")
    numbers = []
    for item in raw:
        number = float(item)
        if not math.isfinite(number):
            raise ValueError(f"camera {name} must be finite")
        numbers.append(number)
    return {"x": numbers[0], "y": numbers[1], "z": numbers[2]}


def _range_pair(scene: Mapping[str, Any], axis: str) -> list[float]:
    value = (scene.get(axis) or {}).get("range")
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError(f"figure is missing the {axis} range")
    pair = [float(value[0]), float(value[1])]
    if not all(math.isfinite(number) for number in pair):
        raise ValueError(f"figure {axis} range must be finite")
    return pair


def camera_record(figure: Any) -> dict[str, Any]:
    """Camera parameters ``build_figure`` already wrote into ``layout.scene``.

    The record is the interactive camera: eye, center, up, projection, and
    the deterministic axis ranges. Plotly does not accept CameraSpec near,
    far, or field of view, so those fields are not part of this record.
    """

    payload = figure if isinstance(figure, Mapping) else _figure_json(figure)
    scene = (payload.get("layout") or {}).get("scene") or {}
    camera = scene.get("camera") or {}
    projection = camera.get("projection") or {}
    if isinstance(projection, Mapping):
        projection = projection.get("type")
    if projection not in {"orthographic", "perspective"}:
        raise ValueError(
            "figure is missing the MatterVis camera projection"
        )
    return {
        "schema": CAMERA_SCHEMA,
        "eye": _xyz(camera.get("eye"), "eye"),
        "center": _xyz(camera.get("center") or {"x": 0.0, "y": 0.0, "z": 0.0}, "center"),
        "up": _xyz(camera.get("up"), "up"),
        "projection": projection,
        "ranges": {
            "x": _range_pair(scene, "xaxis"),
            "y": _range_pair(scene, "yaxis"),
            "z": _range_pair(scene, "zaxis"),
        },
    }


def _style_from_figure(payload: Mapping[str, Any], plan: RenderPlan | None) -> dict[str, Any]:
    if plan is not None:
        return display_style_record(plan)
    meta = (payload.get("layout") or {}).get("meta") or {}
    style = meta.get("mattervis_style") if isinstance(meta, Mapping) else None
    if isinstance(style, Mapping) and style.get("schema") == STYLE_SCHEMA:
        return dict(style)
    return {"schema": STYLE_SCHEMA}


def export_payload(figure: Any, *, plan: RenderPlan | None = None) -> dict[str, Any]:
    """Prepared scene payload for ``setStructure`` and ``setStyle``.

    ``figure`` is the Plotly figure produced from a RenderPlan. The host
    passes this object back; it does not assemble Mesh3d traces.
    """

    if plan is not None and not isinstance(figure, Mapping):
        stamp_display_style(figure, plan)
    payload = _figure_json(figure)
    figure_body = {
        "data": payload.get("data") or [],
        "layout": payload.get("layout") or {},
    }
    return {
        "schema": EXPORT_SCHEMA,
        "figure": figure_body,
        "camera": camera_record(payload),
        "style": _style_from_figure(payload, plan),
    }


def _div_id(div_id: str | None) -> str:
    if div_id is None:
        return "mv" + uuid.uuid4().hex
    if not _DIV_ID.fullmatch(div_id):
        raise ValueError(
            "div_id must be a CSS identifier starting with a letter or underscore"
        )
    return div_id


def _js_json(value: Any) -> str:
    text = json.dumps(value, separators=(",", ":"), allow_nan=False)
    return (
        text.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _library_script(include_plotlyjs: bool | str) -> str:
    if include_plotlyjs is False:
        return ""
    if include_plotlyjs == "directory":
        return '<script charset="utf-8" src="plotly.min.js"></script>\n'
    if include_plotlyjs == "cdn":
        from plotly.io._utils import plotly_cdn_url

        url = plotly_cdn_url()
        return f'<script charset="utf-8" src="{escape(url, quote=True)}"></script>\n'
    if include_plotlyjs is True:
        from plotly.offline import get_plotlyjs

        return "<script>\n" + get_plotlyjs() + "\n</script>\n"
    raise ValueError(f"unsupported Plotly script mode {include_plotlyjs!r}")


def _fragment_html(
    figure: Any,
    *,
    include_plotlyjs: bool | str,
    div_id: str | None,
    plan: RenderPlan | None,
    embed_helper: bool,
) -> str:
    identifier = _div_id(div_id)
    payload = export_payload(figure, plan=plan)
    parts = [_library_script(include_plotlyjs)]
    if embed_helper:
        parts.append("<script>\n" + interactive_helper_script() + "\n</script>\n")
    parts.append(
        f'<div id="{identifier}" class="mattervis-interactive" '
        f'style="width:100%;height:100%;position:relative"></div>\n'
        f'<script>MatterVis.mount(document.getElementById("{identifier}"), '
        f"{_js_json(payload)});</script>\n"
    )
    return "".join(parts)


def _complete_document(
    figure: Any,
    *,
    include_plotlyjs: bool | str,
    div_id: str | None,
) -> str:
    import plotly.io as pio

    kwargs: dict[str, Any] = {
        "include_plotlyjs": include_plotlyjs,
        "full_html": True,
        "post_script": interactive_helper_script(),
        "config": {"responsive": True},
        "include_mathjax": False,
    }
    if div_id is not None:
        kwargs["div_id"] = _div_id(div_id)
    return pio.to_html(figure, **kwargs)


def interactive_html(
    figure: Any,
    *,
    full_html: bool = True,
    include_plotlyjs: bool | str | None = None,
    div_id: str | None = None,
    plan: RenderPlan | None = None,
    embed_helper: bool | None = None,
) -> str:
    """Write either a complete document or an embeddable fragment.

    ``embed_helper`` applies to fragments. The default leaves the helper
    out so several fragments share one copy. Complete documents always
    include it.
    """

    mode = resolve_include_plotlyjs(
        full_html=full_html,
        include_plotlyjs=include_plotlyjs,
    )
    if plan is not None and not isinstance(figure, Mapping):
        stamp_display_style(figure, plan)
    if full_html:
        return _complete_document(
            figure,
            include_plotlyjs=mode,
            div_id=div_id,
        )
    return _fragment_html(
        figure,
        include_plotlyjs=mode,
        div_id=div_id,
        plan=plan,
        embed_helper=bool(embed_helper),
    )


def interactive_fragment(
    figure: Any,
    *,
    include_plotlyjs: bool | str | None = None,
    div_id: str | None = None,
    plan: RenderPlan | None = None,
    embed_helper: bool = False,
) -> str:
    """Fragment for insertion into a host page. No ``<html>`` wrapper."""

    return interactive_html(
        figure,
        full_html=False,
        include_plotlyjs=include_plotlyjs,
        div_id=div_id,
        plan=plan,
        embed_helper=embed_helper,
    )


def write_interactive_html(
    fig: Any,
    output_path: str | Path,
    *,
    full_html: bool = True,
    include_plotlyjs: bool | str | None = None,
    div_id: str | None = None,
    plan: RenderPlan | None = None,
    embed_helper: bool | None = None,
) -> None:
    """Write interactive HTML with the shared document defaults.

    The default is a complete offline document with Plotly.js inlined.
    Pass ``full_html=False`` for a fragment, or pass ``include_plotlyjs``
    to select ``cdn`` or ``directory`` explicitly.
    """

    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        interactive_html(
            fig,
            full_html=full_html,
            include_plotlyjs=include_plotlyjs,
            div_id=div_id,
            plan=plan,
            embed_helper=embed_helper,
        ),
        encoding="utf-8",
    )


def write_shared_interactive_assets(directory: str | Path) -> dict[str, Path]:
    """Write one local Plotly.js and one MatterVis helper. Neither is a CDN URL."""

    from .preview_host import write_shared_plotlyjs

    root = Path(directory)
    plotly_path = write_shared_plotlyjs(root)
    helper_path = root / "mattervis-interactive.js"
    helper_path.write_text(interactive_helper_script(), encoding="utf-8")
    return {"plotly": plotly_path, "helper": helper_path}


def compose_host_page(
    fragments: list[str] | tuple[str, ...],
    *,
    include_plotlyjs: bool | str = True,
    title: str = "MatterVis",
    panel_width: int = 640,
    panel_height: int = 480,
) -> str:
    """One HTML page that loads Plotly.js and the helper once.

    ``include_plotlyjs=True`` inlines Plotly.js. ``"directory"`` (and
    ``False``) reference a sibling ``plotly.min.js`` from
    :func:`write_shared_interactive_assets`. ``"cdn"`` is explicit and is
    not an offline page. Each fragment should be the shared-script form.
    """

    if not fragments:
        raise ValueError("a host page needs at least one fragment")
    if include_plotlyjs in (True, "inline"):
        library = _library_script(True)
    elif include_plotlyjs in (False, "shared", "directory"):
        library = _library_script("directory")
    elif include_plotlyjs == "cdn":
        library = _library_script("cdn")
    else:
        raise ValueError(
            "host include_plotlyjs must be True, False, 'inline', "
            "'directory', 'shared', or 'cdn'"
        )
    panels = []
    for fragment in fragments:
        panels.append(
            f'<section class="mattervis-panel" style="width:{int(panel_width)}px;'
            f'height:{int(panel_height)}px;position:relative">\n{fragment}</section>'
        )
    return (
        "<!DOCTYPE html>\n<html>\n<head>\n<meta charset=\"utf-8\">\n"
        f"<title>{escape(title)}</title>\n"
        f"{library}<script>\n{interactive_helper_script()}\n</script>\n"
        "</head>\n<body>\n"
        + "\n".join(panels)
        + "\n</body>\n</html>\n"
    )


__all__ = [
    "CAMERA_SCHEMA",
    "EXPORT_SCHEMA",
    "STYLE_SCHEMA",
    "camera_record",
    "compose_host_page",
    "display_style_record",
    "export_payload",
    "interactive_fragment",
    "interactive_helper_script",
    "interactive_html",
    "resolve_include_plotlyjs",
    "stamp_display_style",
    "write_interactive_html",
    "write_shared_interactive_assets",
]
