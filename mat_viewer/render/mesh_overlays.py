"""Compile polyhedron and isosurface overlays into render primitives."""

from __future__ import annotations

import colorsys

from typing import Any, Mapping

import numpy as np

from .contracts import LinePrimitive, Primitive, RenderSpec
from .geometry import (
    color_to_rgba,
    mesh_primitive,
    polyhedron_edges_primitive,
    polyhedron_facets,
    polyhedron_primitive,
    triangle_mesh_edge_index_pairs,
    triangle_mesh_edge_segments,
    triangulate_faces,
)

_EDGE_STYLE_KEYS = ("edge_width", "edge_color", "feature_angle")
# Toward-camera depth allowance for restyled edges, as a fraction of the mean
# centre-to-vertex distance. Without it the faces that meet at an edge clip part
# of a wide stroke.
_EDGE_DEPTH_BIAS = 0.03


def _value(record: Any, *names: str, default: Any = ...):
    for name in names:
        if isinstance(record, Mapping) and name in record:
            return record[name]
        if hasattr(record, name):
            return getattr(record, name)
    if default is not ...:
        return default
    raise ValueError(f"record is missing required field; tried {', '.join(names)}")


def _polyhedron_edge_color(color: Any) -> tuple[float, float, float, float]:
    """Return a darker same-hue edge color for a polyhedron material."""
    red, green, blue, alpha = color_to_rgba(color)
    hue, lightness, saturation = colorsys.rgb_to_hls(red, green, blue)
    edge_rgb = colorsys.hls_to_rgb(
        hue,
        max(0.12, lightness * 0.55),
        min(1.0, max(0.30, saturation * 1.10)),
    )
    return (*edge_rgb, alpha)


def _styled_polyhedron(
    semantic_id: str,
    vertices: Any,
    faces: Any,
    *,
    color: Any,
    opacity: float,
    edge_opacity: float,
    edge_color: Any,
    edge_width: float,
    feature_angle: float,
    metadata: dict[str, Any],
) -> list[Primitive]:
    """One polyhedron with flat facets and a caller-styled edge stroke."""
    points = np.asarray(vertices, dtype=float)
    results: list[Primitive] = []
    groups, normals, edges = polyhedron_facets(
        points, faces, feature_angle=feature_angle
    )
    if opacity > 0.0:
        corners: list[np.ndarray] = []
        corner_normals: list[np.ndarray] = []
        for group, normal in zip(groups, normals):
            for face in group:
                triangles = triangulate_faces([faces[face]], len(points))
                corners.extend(points[triangles.ravel()])
                corner_normals.extend([normal] * triangles.size)
        results.append(
            mesh_primitive(
                semantic_id,
                corners,
                np.arange(len(corners)).reshape(-1, 3),
                color,
                normals=corner_normals,
                alpha=opacity,
                metadata=metadata,
            )
        )
    if edge_opacity > 0.0 and edge_width > 0.0 and edges:
        radius = float(np.linalg.norm(points - points.mean(axis=0), axis=1).mean())
        stroke = (
            _polyhedron_edge_color(color)[:3]
            if edge_color is None
            else color_to_rgba(edge_color)[:3]
        )
        results.append(
            LinePrimitive(
                semantic_id=f"{semantic_id}:edges",
                segments=np.asarray([points[list(edge)] for edge in edges]),
                rgba=(*stroke, edge_opacity),
                width_px=edge_width,
                metadata={
                    "kind": "polyhedron_edges",
                    "depth_bias": _EDGE_DEPTH_BIAS * radius,
                },
            )
        )
    return results


def polyhedron_primitives(
    scene: Mapping[str, Any], topology_data: Mapping[str, Any] | None
) -> list[Primitive]:
    results: list[Primitive] = []
    explicit = list(scene.get("polyhedra") or [])
    if topology_data:
        for specification in topology_data.get("spec_results") or []:
            for overlay in specification.get("overlays") or []:
                if not overlay.get("visible", True):
                    continue
                explicit.append(
                    {
                        "vertices": overlay.get("shell_coords"),
                        "faces": (overlay.get("hull") or {}).get("simplices"),
                        "color": overlay.get("color")
                        or specification.get("color")
                        or "#7C5CBF",
                        "opacity": specification.get("opacity", 0.50),
                        "edge_opacity": specification.get("edge_opacity", 0.40),
                        "spec_id": specification.get("spec_id"),
                        # Nested, so the web app's own ``edge_width`` default
                        # does not restyle exports that never asked for it.
                        **(specification.get("edge_style") or {}),
                    }
                )
    for index, item in enumerate(explicit):
        vertices = _value(item, "vertices", "shell_coords", default=[])
        faces = _value(item, "faces", "simplices", default=[])
        if vertices is None or faces is None or len(vertices) == 0 or len(faces) == 0:
            continue
        semantic_id = f"polyhedron:{index}:{_value(item, 'spec_id', default='')}"
        color = _value(item, "color", default="#7C5CBF")
        opacity = float(_value(item, "opacity", default=0.50))
        edge_opacity = float(_value(item, "edge_opacity", default=0.40))
        style = {key: _value(item, key, default=None) for key in _EDGE_STYLE_KEYS}
        if any(value is not None for value in style.values()):
            results.extend(
                _styled_polyhedron(
                    semantic_id,
                    vertices,
                    faces,
                    color=color,
                    opacity=opacity,
                    edge_opacity=edge_opacity,
                    edge_color=style["edge_color"],
                    edge_width=float(
                        1.0 if style["edge_width"] is None else style["edge_width"]
                    ),
                    feature_angle=float(style["feature_angle"] or 0.0),
                    metadata={
                        "kind": "polyhedron",
                        "spec_id": _value(item, "spec_id", default=None),
                    },
                )
            )
            continue
        if opacity > 0.0:
            results.append(
                polyhedron_primitive(
                    semantic_id,
                    vertices,
                    faces,
                    color,
                    alpha=opacity,
                    metadata={
                        "kind": "polyhedron",
                        "spec_id": _value(item, "spec_id", default=None),
                    },
                )
            )
        if edge_opacity > 0.0:
            results.append(
                polyhedron_edges_primitive(
                    f"{semantic_id}:edges",
                    vertices,
                    faces,
                    _polyhedron_edge_color(color),
                    alpha=edge_opacity,
                )
            )
    return results


def isosurface_primitives(
    scene: Mapping[str, Any],
    *,
    render_spec: RenderSpec | None = None,
) -> tuple[list[Primitive], list[str]]:
    """Consume meshes prepared lazily by the optional cube adapter."""
    entries = scene.get("isosurfaces")
    cube_data = scene.get("cube_data")
    if entries is None and cube_data is not None:
        for name in ("isosurfaces", "surface_meshes"):
            candidate = (
                cube_data.get(name)
                if isinstance(cube_data, Mapping)
                else getattr(cube_data, name, None)
            )
            if candidate is not None:
                entries = candidate
                break
    if entries is None:
        if cube_data is not None:
            raise RuntimeError(
                "cube_data has no prepared isosurface meshes; the [cube] adapter "
                "must lazily run marching cubes and populate scene['isosurfaces']"
            )
        return [], []

    results: list[Primitive] = []
    warnings: list[str] = []
    for index, entry in enumerate(entries):
        if isinstance(entry, Mapping):
            vertices = entry.get("vertices")
            if vertices is None:
                vertices = entry.get("verts")
            triangles = entry.get("triangles")
            if triangles is None:
                triangles = entry.get("faces")
            normals = entry.get("normals")
            name = str(entry.get("id") or entry.get("name") or index)
            color = entry.get("color", "#D55E00" if index == 0 else "#0072B2")
            vertex_colors = entry.get("vertex_colors")
            opacity = float(entry.get("opacity", 0.55))
            record = entry.get("metadata")
            if isinstance(record, Mapping):
                material_record = record.get("material")
                if (
                    isinstance(material_record, Mapping)
                    and material_record.get("opacity") is not None
                ):
                    opacity = float(material_record["opacity"])
            metadata = {
                "kind": "isosurface",
                "name": name,
                "phase": entry.get("phase"),
                "level": entry.get("level"),
            }
            # Preserve caller-supplied renderer metadata.  This is especially
            # useful for native analytic primitives (e.g. a true sphere),
            # which still travel through the backend-neutral isosurface API
            # but can use the CPU renderer's exact primitive path.
            extra_metadata = entry.get("metadata")
            if isinstance(extra_metadata, Mapping):
                metadata.update(dict(extra_metadata))
        elif isinstance(entry, (tuple, list)) and len(entry) >= 2:
            vertices, triangles = entry[0], entry[1]
            normals = entry[2] if len(entry) >= 3 else None
            name = str(index)
            color = "#D55E00" if index == 0 else "#0072B2"
            vertex_colors = None
            opacity = 0.55
            metadata = {"kind": "isosurface", "name": name}
        else:
            warnings.append(
                f"isosurface {index} has an unsupported mesh record and was skipped"
            )
            continue
        if vertices is None or triangles is None:
            warnings.append(f"isosurface {name} has no vertices/faces and was skipped")
            continue
        vertex_array = np.asarray(vertices, dtype=float)
        triangle_array = np.asarray(triangles, dtype=np.int64)
        if len(vertex_array) == 0 or len(triangle_array) == 0:
            warnings.append(f"isosurface {name} is empty and was skipped")
            continue
        if render_spec is not None and render_spec.isosurface_mode == "wireframe":
            if vertex_colors is None:
                segments = triangle_mesh_edge_segments(vertex_array, triangle_array)
                endpoint_colors = None
            else:
                pairs = triangle_mesh_edge_index_pairs(vertex_array, triangle_array)
                segments = vertex_array[pairs] if len(pairs) else np.empty((0, 2, 3))
                endpoint_colors = np.asarray(vertex_colors, dtype=float)[pairs]
            results.append(
                LinePrimitive(
                    semantic_id=f"isosurface:{index}:{name}:wireframe",
                    segments=segments,
                    rgba=color_to_rgba(
                        color,
                        alpha=render_spec.isosurface_wireframe_opacity,
                    ),
                    width_px=render_spec.isosurface_wireframe_width,
                    metadata={**metadata, "mode": "wireframe"},
                    endpoint_colors=endpoint_colors,
                )
            )
            continue
        results.append(
            mesh_primitive(
                f"isosurface:{index}:{name}",
                vertex_array,
                triangle_array,
                color,
                normals=normals,
                alpha=opacity,
                metadata=metadata,
                vertex_colors=vertex_colors,
            )
        )
    return results, warnings
