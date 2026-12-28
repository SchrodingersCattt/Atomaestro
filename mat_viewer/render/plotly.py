"""Optional Plotly adapter for backend-neutral :class:`RenderPlan` objects."""

from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from typing import Any

import numpy as np

from .compass_overlay import (
    lattice_compass_clientside_context,
    lattice_compass_layout,
)
from .overlay.labels import PLOTLY_TEXTPOSITION, atom_label_primitives, label_draws
from .contracts import (
    LinePrimitive,
    RENDER_RESULT_SCHEMA,
    RenderPlan,
    RenderResult,
    TextPrimitive,
    TriangleMeshPrimitive,
)
from .atom_marks import MARK_KIND
from .isosurface_material import material_from_record, plotly_surface_kwargs
from .trace_ids import plotly_trace_uid


def _plotly():
    try:
        import plotly.graph_objects as go
        import plotly.io as pio
    except ImportError as exc:  # pragma: no cover - minimal CI
        from ..capabilities import resolve_requirements

        install = resolve_requirements("plotly").install_command
        raise ImportError(
            "The Plotly backend requires the 'plotly' capability. "
            f"Install with: {install}"
        ) from exc
    return go, pio


def _rgba(channels) -> str:
    red, green, blue, alpha = channels
    return (
        f"rgba({round(red * 255)},{round(green * 255)},{round(blue * 255)},{alpha:.8g})"
    )


def _scene_name(index: int) -> str:
    return "scene" if index == 0 else f"scene{index + 1}"


def _tag_trace(trace, primitive):
    """Attach a stable semantic identity for local browser patches."""
    semantic_id = str(getattr(primitive, "semantic_id", "trace"))
    semantic_uid = f"mv:{semantic_id}"
    trace.uid = plotly_trace_uid(semantic_uid)
    meta = dict(getattr(trace, "meta", None) or {})
    metadata = getattr(primitive, "metadata", {}) or {}
    meta["mv_id"] = semantic_uid
    if metadata.get("mv_role"):
        # Explicit latency role (e.g. periodic fade stubs act as bonds for
        # show_minor_only) wins over the primitive kind.
        meta["mv_role"] = str(metadata["mv_role"])
    elif metadata.get("kind"):
        meta["mv_role"] = str(metadata["kind"])
    if "mv_minor" in metadata:
        meta["mv_minor"] = bool(metadata["mv_minor"])
    trace.meta = meta
    return trace


def _primitive_trace(primitive, *, scene: str):
    go, _ = _plotly()
    if isinstance(primitive, TriangleMeshPrimitive):
        vertices = primitive.vertices
        triangles = primitive.triangles
        payload: dict[str, Any] = {
            "x": vertices[:, 0],
            "y": vertices[:, 1],
            "z": vertices[:, 2],
            "i": triangles[:, 0],
            "j": triangles[:, 1],
            "k": triangles[:, 2],
            "opacity": primitive.rgba[3],
            "flatshading": primitive.vertex_normals is None,
            "name": primitive.semantic_id,
            "hoverinfo": "name",
            "showscale": False,
            "scene": scene,
        }
        if primitive.metadata.get("kind") == MARK_KIND:
            payload["lighting"] = {
                "ambient": 1.0, "diffuse": 0.0, "specular": 0.0, "fresnel": 0.0,
            }
        if primitive.metadata.get("kind") == "isosurface":
            payload.update(
                plotly_surface_kwargs(
                    material_from_record(
                        primitive.metadata.get("material"),
                        opacity=float(primitive.rgba[3]),
                    )
                )
            )
        if primitive.vertex_colors is None:
            payload["color"] = _rgba((*primitive.rgba[:3], 1.0))
        else:
            payload["vertexcolor"] = [
                _rgba((*tuple(rgb), 1.0)) for rgb in primitive.vertex_colors
            ]
        return _tag_trace(go.Mesh3d(**payload), primitive)
    if isinstance(primitive, LinePrimitive):
        if primitive.endpoint_colors is not None:
            raise ValueError(
                "Plotly does not render per-endpoint isosurface wireframe colors; "
                "use the CPU backend or isosurface_mode='surface'"
            )
        coordinates = [[], [], []]
        for start, end in primitive.segments:
            for axis in range(3):
                coordinates[axis].extend((start[axis], end[axis], None))
        return _tag_trace(go.Scatter3d(
            x=coordinates[0],
            y=coordinates[1],
            z=coordinates[2],
            mode="lines",
            line={
                "color": _rgba(primitive.rgba),
                "width": primitive.width_px,
                "dash": "solid" if not primitive.dash else "dash",
            },
            name=primitive.semantic_id,
            hoverinfo="name",
            showlegend=False,
            scene=scene,
        ), primitive)
    if isinstance(primitive, TextPrimitive):
        slot = primitive.metadata.get("label_slot")
        shared = primitive.metadata.get("kind") == "atom_label" and slot is not None
        return _tag_trace(go.Scatter3d(
            x=[primitive.position[0]],
            y=[primitive.position[1]],
            z=[primitive.position[2]],
            mode="text",
            text=[primitive.text],
            # Plotly places 3D text by compass position, not by pixel offset:
            # a shared label keeps its slot direction and the 96 dpi pixel size.
            textposition=PLOTLY_TEXTPOSITION[slot] if shared else "middle center",
            textfont={
                "color": _rgba(primitive.rgba),
                "size": primitive.size_pt * 96.0 / 72.0 if shared else primitive.size_pt,
            },
            name=primitive.semantic_id,
            hoverinfo="skip",
            showlegend=False,
            scene=scene,
        ), primitive)
    raise TypeError(f"unsupported RenderPlan primitive: {type(primitive).__name__}")


def _with_shared_labels(plan, viewport):
    """Keep only the atom labels the shared layout shows, tagged with their slot."""

    draws = label_draws(plan, viewport) if atom_label_primitives(viewport) else None
    if draws is None:
        return viewport
    slots = {draw.primitive.semantic_id: draw.slot for draw in draws}
    primitives = []
    for primitive in viewport.primitives:
        if isinstance(primitive, TextPrimitive) and primitive.metadata.get("kind") == "atom_label":
            if primitive.semantic_id not in slots:
                continue
            primitive = replace(
                primitive,
                metadata={**dict(primitive.metadata), "label_slot": slots[primitive.semantic_id]},
            )
        primitives.append(primitive)
    return replace(viewport, primitives=tuple(primitives))


# Automatic HTML batching starts at this many batchable meshes. Median open time
# in headless Chrome, unbatched vs batched: 2.3 s / 1.7 s at 200 meshes,
# 3.5 s / 1.7 s at 400, 6.4 s / 2.2 s at 1000.
AUTO_BATCH_MIN_MESHES = 400


def _batchable(item) -> bool:
    """Whether ``_mesh_batches`` may merge this primitive with others."""

    kind = item.metadata.get("kind")
    role = item.metadata.get("mv_role", kind)
    return (
        isinstance(item, TriangleMeshPrimitive)
        and item.vertex_colors is None
        and ((kind in ("atom", "bond") and role == kind)
             or (kind == "periodic_fade_stub" and role == "bond"))
    )


def _auto_batch(plan: RenderPlan) -> bool:
    """Whether an HTML export of ``plan`` batches when the caller did not say."""

    if plan.metadata.get("atom_property_color"):
        return False
    count = sum(
        _batchable(item) for viewport in plan.viewports for item in viewport.primitives
    )
    return count >= AUTO_BATCH_MIN_MESHES


def _mesh_batches(viewport, scene):
    """Batch atoms, bonds and periodic fade stubs that share one material.

    The group key is kind, exact RGBA (alpha included), presence of normals,
    ``double_sided`` and ``mv_minor``. Opaque and translucent atoms and bonds
    both group; overlapping translucent surfaces may composite slightly
    differently. A group sits where its first member was. Plotly draws all
    opaque meshes before all translucent ones, whatever the trace order.
    """
    groups = {}
    order = []
    for item in viewport.primitives:
        if not _batchable(item):
            order.append([item])
            continue
        key = (item.metadata["kind"], item.rgba, item.vertex_normals is None, item.double_sided,
               item.metadata.get("mv_minor"))
        if key not in groups:
            groups[key] = []
            order.append(groups[key])
        groups[key].append(item)

    go, _ = _plotly()
    for group in order:
        first = group[0]
        if len(group) == 1:
            yield _primitive_trace(first, scene=scene)
            continue
        vertices, triangles, labels, ranges = [], [], [], []
        offset = 0
        for item in group:
            count = len(item.vertices)
            vertices.append(item.vertices)
            triangles.append(item.triangles + offset)
            labels.extend([item.semantic_id] * count)
            ranges.append((item.semantic_id, offset, offset + count))
            offset += count
        x, y, z = np.concatenate(vertices).T
        i, j, k = np.concatenate(triangles).T
        kind = first.metadata["kind"]
        batch_id = f"mv:batch:{scene}:{first.semantic_id}"
        meta = {"mv_id": batch_id, "mv_role": first.metadata.get("mv_role", kind),
                "mv_vertex_ranges": ranges}
        if "mv_minor" in first.metadata:
            meta["mv_minor"] = bool(first.metadata["mv_minor"])
        yield go.Mesh3d(
            x=x, y=y, z=z, i=i, j=j, k=k, scene=scene,
            color=_rgba((*first.rgba[:3], 1.0)), opacity=first.rgba[3],
            flatshading=first.vertex_normals is None,
            name=kind, text=labels, hoverinfo="text", showscale=False,
            uid=plotly_trace_uid(batch_id), meta=meta,
        )


def _viewport_traces(viewport, *, scene: str, property_active: bool, batch_meshes: bool = False):
    """Batch property-coloured atom meshes without changing other primitives."""

    if batch_meshes and not property_active:
        return _mesh_batches(viewport, scene)
    if not property_active:
        return [
            _primitive_trace(primitive, scene=scene)
            for primitive in viewport.primitives
        ]
    go, _ = _plotly()
    groups: dict[tuple[Any, ...], list[TriangleMeshPrimitive]] = {}
    others = []
    for primitive in viewport.primitives:
        if (
            isinstance(primitive, TriangleMeshPrimitive)
            and primitive.metadata.get("kind") == "atom"
        ):
            property_fill = bool(primitive.metadata.get("property_color_applied"))
            key = (
                "property" if property_fill else "override",
                round(float(primitive.rgba[3]), 6),
                None if property_fill else tuple(primitive.rgba[:3]),
                # Never merge major and minor atoms: the runtime
                # show_minor_only restyle hides whole traces by mv_minor.
                bool(primitive.metadata.get("mv_minor", False)),
            )
            groups.setdefault(key, []).append(primitive)
        else:
            others.append(_primitive_trace(primitive, scene=scene))
    atom_traces = []
    for (kind, opacity, solid_rgb, is_minor), primitives in groups.items():
        vertices = []
        triangles = []
        vertex_colors = []
        offset = 0
        for primitive in primitives:
            vertices.append(primitive.vertices)
            triangles.append(primitive.triangles + offset)
            offset += len(primitive.vertices)
            if kind == "property":
                vertex_colors.extend(
                    [_rgba((*primitive.rgba[:3], 1.0))] * len(primitive.vertices)
                )
        joined_vertices = np.concatenate(vertices, axis=0)
        joined_triangles = np.concatenate(triangles, axis=0)
        batch_id = f"mv:atom:{kind}:{opacity}:{solid_rgb}"
        if is_minor:
            # Keep the historical id for major batches; minors get a suffix.
            batch_id += ":minor"
        payload = {
            "x": joined_vertices[:, 0],
            "y": joined_vertices[:, 1],
            "z": joined_vertices[:, 2],
            "i": joined_triangles[:, 0],
            "j": joined_triangles[:, 1],
            "k": joined_triangles[:, 2],
            "opacity": opacity,
            "flatshading": all(item.vertex_normals is None for item in primitives),
            "name": "atom property" if kind == "property" else "atom group override",
            "hoverinfo": "name",
            "showscale": False,
            "scene": scene,
            "uid": plotly_trace_uid(batch_id),
            "meta": {"mv_id": batch_id, "mv_role": "atom", "mv_minor": is_minor},
        }
        if kind == "property":
            payload["vertexcolor"] = vertex_colors
        else:
            payload["color"] = _rgba((*solid_rgb, 1.0))
        atom_traces.append(go.Mesh3d(**payload))
    return [*atom_traces, *others]


def _viewport_points(viewport) -> np.ndarray:
    from .isosurface_framing import (
        primitive_is_frame_decoration,
        viewport_has_isosurface,
    )

    points: list[np.ndarray] = []
    # When an isosurface is drawn, cell-box and axis lines must not expand
    # the Plotly data radius past the CameraSpec fit. Structure-only plans
    # still contribute every primitive; their ortho scale already includes
    # the cell when that is the requested frame.
    hide_decoration = viewport_has_isosurface(viewport.primitives)
    for primitive in viewport.primitives:
        if hide_decoration and primitive_is_frame_decoration(primitive):
            continue
        if isinstance(primitive, TriangleMeshPrimitive):
            points.append(np.asarray(primitive.vertices, dtype=float))
        elif isinstance(primitive, LinePrimitive):
            points.append(np.asarray(primitive.segments, dtype=float).reshape(-1, 3))
        elif isinstance(primitive, TextPrimitive):
            points.append(np.asarray([primitive.position], dtype=float))
    if not points:
        return np.asarray([viewport.camera.target], dtype=float)
    return np.concatenate(points, axis=0)


def _scene_layout(viewport, *, aspect: float) -> dict[str, Any]:
    camera = viewport.camera
    direction = np.asarray(camera.position) - np.asarray(camera.target)
    target = np.asarray(camera.target, dtype=float)
    points = _viewport_points(viewport)
    data_radius = float(
        np.max(np.linalg.norm(points - target[None, :], axis=1), initial=0.0)
    )
    framing_radius = max(
        data_radius,
        float(camera.ortho_scale) * max(1.0, float(aspect)),
        1.0e-6,
    )
    eye = direction / framing_radius
    up = np.asarray(camera.up, dtype=float)
    up /= np.linalg.norm(up)
    x, y, width, height = viewport.rect
    axis_ranges = [
        [float(target[axis] - framing_radius), float(target[axis] + framing_radius)]
        for axis in range(3)
    ]
    return {
        "domain": {"x": [x, x + width], "y": [1.0 - y - height, 1.0 - y]},
        "aspectmode": "cube",
        "camera": {
            "eye": {"x": eye[0], "y": eye[1], "z": eye[2]},
            "up": {"x": up[0], "y": up[1], "z": up[2]},
            "center": {"x": 0.0, "y": 0.0, "z": 0.0},
            "projection": {"type": camera.projection},
        },
        "xaxis": {"visible": False, "range": axis_ranges[0], "autorange": False},
        "yaxis": {"visible": False, "range": axis_ranges[1], "autorange": False},
        "zaxis": {"visible": False, "range": axis_ranges[2], "autorange": False},
        "bgcolor": _rgba((0.0, 0.0, 0.0, 0.0)),
    }


def _add_lattice_compass(figure, plan: RenderPlan, viewport) -> None:
    x, y, width_fraction, height_fraction = viewport.rect
    local_width = max(1, int(round(plan.width * width_fraction)))
    local_height = max(1, int(round(plan.height * height_fraction)))
    items = lattice_compass_layout(
        plan.metadata,
        viewport,
        local_width,
        local_height,
    )
    for item in items:
        end_x = x + item.end[0] / local_width * width_fraction
        end_y = 1.0 - y - item.end[1] / local_height * height_fraction
        label_x = x + item.label_at[0] / local_width * width_fraction
        label_y = 1.0 - y - item.label_at[1] / local_height * height_fraction
        if item.dot:
            radius = 3.5
            figure.add_shape(
                type="circle",
                xref="paper",
                yref="paper",
                x0=end_x - radius / plan.width,
                x1=end_x + radius / plan.width,
                y0=end_y - radius / plan.height,
                y1=end_y + radius / plan.height,
                line={"color": item.color, "width": 1},
                fillcolor=item.color,
                layer="above",
            )
        else:
            figure.add_annotation(
                x=end_x,
                y=end_y,
                xref="paper",
                yref="paper",
                ax=item.start[0] - item.end[0],
                ay=item.start[1] - item.end[1],
                axref="pixel",
                ayref="pixel",
                text="",
                showarrow=True,
                arrowhead=2,
                arrowsize=1.0,
                arrowwidth=2.2,
                arrowcolor=item.color,
            )
        figure.add_annotation(
            x=label_x,
            y=label_y,
            xref="paper",
            yref="paper",
            text=f"<b>{item.label}</b>",
            showarrow=False,
            font={"color": item.color, "size": 12},
        )


def build_figure(
    plan: RenderPlan,
    *,
    interactive: bool = False,
    batch_meshes: bool = False,
):
    """Convert a plan into a Plotly figure.

    ``batch_meshes`` groups atom, bond and periodic fade meshes by material,
    opaque or translucent. Overlapping translucent surfaces may composite
    slightly differently. A plan with atom property colouring ignores the
    option; :func:`render` reports that in ``RenderResult.warnings``.

    The default here is off, so hosts keep one trace per primitive. Only
    :func:`render` decides automatically.
    """
    go, _ = _plotly()
    figure = go.Figure()
    live_compass = interactive and len(plan.viewports) == 1
    scene_layouts: dict[str, Any] = {}
    for index, viewport in enumerate(plan.viewports):
        scene = _scene_name(index)
        viewport_aspect = (plan.width * viewport.rect[2]) / max(
            plan.height * viewport.rect[3], 1.0e-12
        )
        scene_layouts[scene] = _scene_layout(viewport, aspect=viewport_aspect)
        for trace in _viewport_traces(
            _with_shared_labels(plan, viewport),
            scene=scene,
            property_active=bool(plan.metadata.get("atom_property_color")),
            batch_meshes=batch_meshes,
        ):
            figure.add_trace(trace)
        if not live_compass:
            _add_lattice_compass(figure, plan, viewport)
    compass_context = (
        lattice_compass_clientside_context(plan.metadata, plan.width, plan.height)
        if live_compass
        else None
    )
    from .property_colorbar import add_plotly_colorbar

    add_plotly_colorbar(figure, plan)
    figure.update_layout(
        **scene_layouts,
        width=plan.width,
        height=plan.height,
        margin={"l": 0, "r": 0, "t": 0, "b": 0},
        paper_bgcolor=_rgba(plan.background),
        plot_bgcolor=_rgba(plan.background),
        showlegend=False,
        meta={"compass": compass_context} if compass_context else {},
    )
    return figure


def interactive_document(
    figure: Any,
    *,
    include_plotlyjs: bool | str = True,
    plan: RenderPlan | None = None,
) -> bytes:
    """Complete interactive HTML document for one Plotly figure.

    The default inlines Plotly.js so the file works offline. ``"directory"``
    references a sibling ``plotly.min.js`` instead of embedding a second copy.
    A CDN URL is not a mode of this writer. Fragments and an explicit CDN
    script go through :func:`mat_viewer.render.html_export.interactive_html`.
    """

    if include_plotlyjs == "cdn":
        raise ValueError(
            "a complete interactive document loads Plotly.js inline or from "
            "a local plotly.min.js; a CDN script is not a substitute"
        )
    from .html_export import interactive_html

    return interactive_html(
        figure,
        full_html=True,
        include_plotlyjs=include_plotlyjs,
        plan=plan,
    ).encode("utf-8")


def render(
    plan: RenderPlan,
    output: str | Path | None = None,
    *,
    batch_meshes: bool | None = None,
) -> RenderResult:
    """Render a plan through Plotly; failures are never sent to another backend.

    ``batch_meshes`` applies to HTML only; see :func:`build_figure`. ``None``
    (default) batches an HTML document that has at least
    ``AUTO_BATCH_MIN_MESHES`` batchable meshes and no atom property colouring.
    ``True`` always batches and ``False`` never does. ``True`` with atom
    property colouring has no effect and the result carries a warning.
    ``result.metadata["batch_meshes"]`` is the value that was applied.
    """
    _, pio = _plotly()
    path = Path(output).expanduser().resolve() if output is not None else None
    output_format = path.suffix.lower().lstrip(".") if path is not None else "html"
    if batch_meshes and output_format != "html":
        raise ValueError("batch_meshes requires Plotly HTML output")
    if batch_meshes is None:
        batched = output_format == "html" and _auto_batch(plan)
    else:
        batched = bool(batch_meshes) and not plan.metadata.get("atom_property_color")
    figure = build_figure(plan, interactive=output_format == "html", batch_meshes=batched)
    if output_format not in {"html", "png", "pdf", "svg"}:
        raise ValueError("Plotly output must be HTML, PNG, PDF, or SVG")
    scale = int(plan.metadata.get("scale", 1))
    try:
        if output_format == "html":
            data = interactive_document(figure, plan=plan)
        else:
            data = pio.to_image(
                figure,
                format=output_format,
                width=plan.width,
                height=plan.height,
                scale=scale,
            )
    except Exception as exc:
        requirement = "plotly" if output_format == "html" else "plotly-export"
        raise RuntimeError(
            f"Plotly {output_format} export failed; no fallback was attempted. "
            f"Check `mat-vis capabilities --require {requirement} --json`. "
            f"Original error: {type(exc).__name__}: {exc}"
        ) from exc
    if output_format == "png":
        from .export import tag_plotly_png

        data = tag_plotly_png(data, plan.metadata.get("ortep_adp"))
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    camera_warning = (
        "Plotly preserves the RenderPlan target, direction, up vector, projection, "
        "and deterministic axis ranges, but Plotly does not expose exact "
        "CameraSpec near/far planes or field-of-view control."
    )
    warnings = (*plan.warnings, camera_warning)
    if batch_meshes and plan.metadata.get("atom_property_color"):
        warnings += (
            "batch_meshes had no effect: atom property colouring is active, "
            "so the property colour grouping was kept.",
        )
    return RenderResult(
        schema=RENDER_RESULT_SCHEMA,
        backend="plotly",
        format=output_format,
        width=plan.width * (scale if output_format == "png" else 1),
        height=plan.height * (scale if output_format == "png" else 1),
        plan_sha256=plan.fingerprint(),
        output_sha256=sha256(data).hexdigest(),
        output=path,
        data=None if path is not None else data,
        warnings=warnings,
        metadata={
            "fallback": None,
            "scale": scale,
            "batch_meshes": batched,
            "camera_mapping": "deterministic-range approximation",
        },
    )


__all__ = ["build_figure", "interactive_document", "render"]
