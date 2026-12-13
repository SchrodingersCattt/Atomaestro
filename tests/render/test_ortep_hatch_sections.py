"""Principal-section ORTEP hatch shared by CPU, Plotly, and flat export."""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
import pytest

from mat_viewer.render.camera import CameraTransform
from mat_viewer.render.contracts import CameraSpec
from mat_viewer.render.cpu import render
from mat_viewer.render.cpu.raster import render_rgba
from mat_viewer.render.cpu.vector import vector_scene
from mat_viewer.render.ellipsoid_sections import (
    HATCH_SURFACE_SCALE,
    section_sample_count,
    visible_principal_hatch,
)
from mat_viewer.render.geometry import (
    ellipsoid_hatch_primitive,
    ellipsoid_principal_axes,
)
from mat_viewer.render.planning import prepare_render

_SURFACE = HATCH_SURFACE_SCALE


def _unit(view) -> np.ndarray:
    vector = np.asarray(view, dtype=float)
    return vector / np.linalg.norm(vector)


def _rotation() -> np.ndarray:
    cosine, sine = math.cos(0.7), math.sin(0.7)
    about_y = np.array(
        [[cosine, 0.0, sine], [0.0, 1.0, 0.0], [-sine, 0.0, cosine]]
    )
    cosine, sine = math.cos(0.4), math.sin(0.4)
    about_z = np.array(
        [[cosine, -sine, 0.0], [sine, cosine, 0.0], [0.0, 0.0, 1.0]]
    )
    return about_z @ about_y


def _rotated(eigenvalues) -> np.ndarray:
    basis = _rotation()
    return basis @ np.diag(eigenvalues) @ basis.T


def _primitive(displacement, view, **kwargs):
    return ellipsoid_hatch_primitive(
        "hatch",
        (0.0, 0.0, 0.0),
        displacement,
        view,
        line_count=kwargs.pop("line_count", 4),
        arc_samples=kwargs.pop("arc_samples", 16),
        **kwargs,
    )


def _frame(points, displacement, probability=0.5):
    lengths, axes = ellipsoid_principal_axes(displacement, probability=probability)
    local = np.asarray(points, dtype=float) @ axes
    scaled = np.divide(
        local,
        lengths,
        out=np.zeros_like(local),
        where=lengths > 1e-8,
    )
    return local, scaled, lengths, axes


def _alignment(points, displacement, view, probability=0.5) -> np.ndarray:
    local, _scaled, lengths, axes = _frame(points, displacement, probability)
    direction = axes.T @ _unit(view)
    unit = np.divide(
        local,
        lengths * _SURFACE,
        out=np.zeros_like(local),
        where=lengths > 1e-8,
    )
    score = np.zeros(len(unit))
    for index in range(3):
        if lengths[index] > 1e-8:
            score += (unit[:, index] / lengths[index]) * direction[index]
    return score


def _points(primitive) -> np.ndarray:
    if primitive.segments.size == 0:
        return np.zeros((0, 3))
    return primitive.segments.reshape(-1, 3)


def test_oblique_sections_keep_only_the_camera_facing_half():
    displacement = np.diag([0.20, 0.05, 0.02])
    view = np.array([1.0, 0.2, 0.3])
    primitive = _primitive(displacement, view)
    points = _points(primitive)
    _local, scaled, _lengths, _axes = _frame(points, displacement)
    on_section = np.min(np.abs(scaled), axis=1) < 1e-5
    interior = np.min(np.abs(scaled), axis=1) > 1e-3

    assert primitive.depth_test is True
    assert primitive.metadata["kind"] == "ortep_hatch"
    assert primitive.metadata["closed_sections"] == 0
    assert on_section.any()
    assert interior.any()
    assert np.allclose(np.linalg.norm(scaled, axis=1), _SURFACE, atol=1e-6)
    assert np.all(_alignment(points, displacement, view) >= -1e-6)
    assert np.all(scaled[interior] > 0.0)

    samples = section_sample_count(16)
    assert primitive.metadata["section_segments"] == 3 * (samples // 2)
    assert primitive.metadata["section_segments"] < 3 * samples
    for axis in range(3):
        pair = [index for index in range(3) if index != axis]
        quad = scaled[on_section & (np.abs(scaled[:, axis]) < 1e-5)][:, pair]
        assert np.any(quad[:, 0] > 0.5)
        assert np.any(quad[:, 1] > 0.5)
        # A facing semicircle can enter one negative axis, not the far quadrant.
        assert not np.any((quad[:, 0] < -0.5) & (quad[:, 1] < -0.5))


def test_face_on_section_stays_closed_and_the_other_two_are_diameters():
    displacement = np.diag([0.20, 0.05, 0.02])
    view = np.array([0.0, 0.0, 1.0])
    primitive = _primitive(displacement, view, arc_samples=16)
    points = _points(primitive)
    _local, scaled, _lengths, _axes = _frame(points, displacement)
    on_xy = np.abs(scaled[:, 2]) < 1e-5
    xy = scaled[on_xy][:, :2]
    assert primitive.metadata["closed_sections"] == 1
    assert np.any(xy[:, 0] > 0.9) and np.any(xy[:, 0] < -0.9)
    assert np.any(xy[:, 1] > 0.9) and np.any(xy[:, 1] < -0.9)
    on_xz = np.abs(scaled[:, 1]) < 1e-5
    assert np.all(scaled[on_xz, 2] >= -1e-6)
    assert np.any(scaled[on_xz, 0] > 0.9) and np.any(scaled[on_xz, 0] < -0.9)
    samples = section_sample_count(16)
    assert primitive.metadata["section_segments"] == samples + 2 * (samples // 2)


def test_reverse_view_flips_the_octant_and_the_visible_half():
    displacement = np.diag([0.12, 0.04, 0.02])
    forward_view = np.array([0.6, -0.2, 0.5])
    forward = _points(_primitive(displacement, forward_view))
    backward = _points(_primitive(displacement, -forward_view))
    _local, forward_scaled, _lengths, _axes = _frame(forward, displacement)
    _local, backward_scaled, _lengths, _axes = _frame(backward, displacement)
    forward_interior = forward_scaled[np.min(np.abs(forward_scaled), axis=1) > 1e-3]
    backward_interior = backward_scaled[np.min(np.abs(backward_scaled), axis=1) > 1e-3]
    forward_signs = np.sign(np.median(forward_interior, axis=0))
    backward_signs = np.sign(np.median(backward_interior, axis=0))
    assert np.all(forward_signs != 0.0)
    assert np.all(backward_signs == -forward_signs)
    assert np.all(_alignment(forward, displacement, forward_view) >= -1e-6)
    assert np.all(_alignment(backward, displacement, -forward_view) >= -1e-6)


def test_non_axis_aligned_tensor_stays_on_the_facing_surface():
    displacement = _rotated((0.08, 0.03, 0.01))
    view = np.array([-0.4, 0.2, 0.9])
    primitive = _primitive(displacement, view)
    points = _points(primitive)
    _local, scaled, _lengths, _axes = _frame(points, displacement)
    assert np.all(np.isfinite(points))
    assert np.allclose(np.linalg.norm(scaled, axis=1), _SURFACE, atol=1e-5)
    assert np.all(_alignment(points, displacement, view) >= -1e-5)
    assert primitive.metadata["closed_sections"] == 0
    interior = scaled[np.min(np.abs(scaled), axis=1) > 1e-3]
    assert len(interior) > 0
    assert np.all(np.sign(interior) == np.sign(interior[:1]))


def test_zero_eigenvalues_stay_finite_without_dividing_by_length():
    cases = (
        np.diag([0.05, 0.02, 0.0]),
        np.zeros((3, 3)),
        _rotated((0.04, 0.0, 0.01)),
    )
    for displacement in cases:
        primitive = _primitive(displacement, (0.2, -0.4, 0.9))
        assert np.all(np.isfinite(primitive.segments))
        points = _points(primitive)
        if len(points) == 0:
            continue
        local, _scaled, lengths, _axes = _frame(points, displacement)
        zero_axes = np.flatnonzero(lengths <= 1e-8)
        if len(zero_axes):
            assert np.max(np.abs(local[:, zero_axes])) < 1e-8


def test_hatch_arc_endpoints_lie_on_a_principal_section():
    displacement = _rotated((0.09, 0.04, 0.015))
    view = np.array([0.3, 0.5, 0.2])
    lengths, axes = ellipsoid_principal_axes(displacement, probability=0.5)
    curves = visible_principal_hatch(
        np.zeros(3), lengths, axes, _unit(view), line_count=4, arc_samples=12
    )
    assert curves.hatch
    for arc in curves.hatch:
        ends = np.vstack((arc[0], arc[-1]))
        local = ends @ axes
        scaled = local / lengths
        assert np.min(np.abs(scaled), axis=1).max() < 1e-6
        assert np.allclose(np.linalg.norm(scaled, axis=1), _SURFACE, atol=1e-6)


def test_plotly_and_flat_use_the_same_visible_sections():
    pytest.importorskip("plotly")
    from mat_viewer.ortep.core import ellipsoid_principal_axes as ortep_axes
    from mat_viewer.ortep.core import ortep_octant_hatch_traces
    from mat_viewer.ortep.flat_render import render_ortep_flat

    displacement = np.diag([0.06, 0.03, 0.012])
    view = np.array([0.4, 0.1, 0.8])
    atom = {
        "label": "C1",
        "elem": "C",
        "cart": [0.2, -0.1, 0.05],
        "color": "#336699",
        "U": displacement,
        "uiso": 0.03,
        "occ": 1.0,
    }
    style = {
        "ortep_probability": 0.5,
        "ortep_octant_hatching": True,
        "ortep_octant_hatch_lines": 4,
        "ortep_octant_hatch_arc_pts": 12,
        "ortep_z_lift_hatch": 0.06,
        "show_labels": False,
        "figsize": (4, 4),
        "dpi": 80,
    }
    scene = {
        "draw_atoms": [atom],
        "bonds": [],
        "view_direction": view.tolist(),
    }
    lengths, axes = ortep_axes(displacement, probability=0.5, uiso=0.03)
    direction = _unit(view)
    curves = visible_principal_hatch(
        atom["cart"],
        lengths,
        axes,
        direction,
        line_count=4,
        arc_samples=13,
    )
    lift = direction * 0.06
    traces = ortep_octant_hatch_traces(scene, style)
    by_name = {trace.name: trace for trace in traces}
    _assert_trace_matches(by_name["ortep-octant-hatch"], curves.hatch, lift)
    _assert_trace_matches(by_name["ortep-octant-edges"], curves.sections, lift)

    figure = render_ortep_flat(scene, style)
    drawn = figure.axes[0].collections[0].get_segments()
    from mat_viewer.ortep.core import _probability_scale

    flat_lengths = lengths * (
        _probability_scale(0.5, dimensions=2) / _probability_scale(0.5, dimensions=3)
    )
    flat_curves = visible_principal_hatch(
        atom["cart"],
        flat_lengths,
        axes,
        direction,
        line_count=4,
        arc_samples=13,
    )
    from mat_viewer.math.rotation import view_rotation

    basis = view_rotation(view, None)
    expected = []
    for polyline in (*flat_curves.sections, *flat_curves.hatch):
        xy = np.column_stack((polyline @ basis[0], polyline @ basis[1]))
        expected.extend(xy[index : index + 2] for index in range(len(xy) - 1))
    assert len(drawn) == len(expected)
    assert np.allclose(np.asarray(drawn), np.asarray(expected), atol=1e-9)
    # k_2D / k_3D is the flat probability definition, about 0.766 at p=0.5.
    ratio = flat_lengths[0] / lengths[0]
    assert ratio == pytest.approx(
        _probability_scale(0.5, dimensions=2) / _probability_scale(0.5, dimensions=3)
    )
    assert ratio < 1.0


def _assert_trace_matches(trace, polylines, lift) -> None:
    expected = [np.asarray(poly, dtype=float) + lift for poly in polylines]
    actual = _split_trace(trace)
    assert len(actual) == len(expected)
    for got, want in zip(actual, expected):
        assert np.allclose(got, want, atol=1e-9)


def _split_trace(trace) -> list[np.ndarray]:
    xs, ys, zs = list(trace.x), list(trace.y), list(trace.z)
    polylines: list[list[list[float]]] = []
    current: list[list[float]] = []
    for x_value, y_value, z_value in zip(xs, ys, zs):
        if x_value is None:
            if current:
                polylines.append(current)
                current = []
            continue
        current.append([float(x_value), float(y_value), float(z_value)])
    if current:
        polylines.append(current)
    return [np.asarray(polyline, dtype=float) for polyline in polylines]


def test_translucent_raster_and_vector_omit_the_back_half(tmp_path):
    displacement = np.diag([0.05, 0.02, 0.012])
    camera = CameraSpec(
        position=(2.2, 0.7, 1.5),
        target=(0.0, 0.0, 0.0),
        up=(0.0, 0.0, 1.0),
        projection="orthographic",
        near=0.05,
        far=20.0,
        ortho_scale=1.15,
    )
    scene = {
        "draw_atoms": [
            {
                "elem": "C",
                "label": "C1",
                "cart": [0.0, 0.0, 0.0],
                "U": displacement,
                "color": "#FFE08A",
                "occupancy": 0.35,
                "is_disordered": True,
            }
        ]
    }
    plan = prepare_render(
        scene,
        camera=camera,
        render={
            "representation": "ortep",
            "shading": "flat",
            "ortep_mode": "hatch",
            "lighting": "unlit",
            "show_cell": False,
            "show_axes": False,
            "show_labels": False,
            "width": 220,
            "height": 220,
            "sphere_detail": (6, 10),
            "background": (1.0, 1.0, 1.0, 1.0),
        },
    )
    body = next(item for item in plan.primitives if item.metadata.get("kind") == "atom")
    hatch = next(item for item in plan.primitives if item.semantic_id.endswith(":hatch"))
    assert body.rgba[3] == pytest.approx(0.35)
    assert hatch.metadata["closed_sections"] == 0
    view = np.asarray(camera.position) - np.asarray(camera.target)
    emitted = hatch.segments.reshape(-1, 3)
    assert np.all(_alignment(emitted, displacement, view) >= -1e-5)

    # Drop the principal-axis spokes for the pixel measurement. Those spokes
    # are full diameters and are not the section curves under test. The plan
    # above is the product plan; this copy only isolates section ink.
    measured = replace(
        plan.viewports[0],
        primitives=tuple(
            item
            for item in plan.viewports[0].primitives
            if not item.semantic_id.endswith(":axes")
        ),
    )
    measured_plan = replace(plan, viewports=(measured,))
    rgba = render_rgba(measured_plan)
    transform = CameraTransform(camera, plan.width, plan.height)
    front, back = _front_and_back_samples(displacement, view)
    assert _neighborhood_darkness(rgba, transform, front) > 180.0
    isolated_back = _samples_away_from_segments(
        transform, back, hatch.segments, min_pixels=4.5
    )
    assert len(isolated_back) >= 2
    assert _neighborhood_darkness(rgba, transform, isolated_back) < 90.0

    _polygons, pieces = vector_scene(
        plan.viewports[0], plan.width, plan.height, lighting="unlit"
    )
    hatch_pieces = [piece for piece in pieces if piece.semantic_id.endswith(":hatch")]
    assert hatch_pieces
    # SVG and PDF are drawn from these pieces. Every front-section midpoint
    # must land on one of them; the primitive has no back-half samples to draw.
    screen_midpoints = transform.project_world(
        0.5 * (hatch.segments[:, 0] + hatch.segments[:, 1])
    ).xy
    assert np.all(
        [
            _distance_to_screen_pieces(point, hatch_pieces) < 1.5
            for point in screen_midpoints
        ]
    )

    # arc_samples=18 draws 72 samples on a full section. The facing half of
    # each of the three sections is 36 segments (108). The front-octant
    # hatch is 85. A wall-clock cap is the wrong check: this SVG+PDF export
    # was 6.3 s locally and 13.3 s on the Python 3.10 full-test runner.
    assert hatch.metadata["section_segments"] == 108
    assert hatch.metadata["hatch_segments"] == 85
    assert len(hatch_pieces) <= 4 * int(hatch.segments.shape[0])

    svg = render(plan, format="svg").data
    pdf = render(plan, format="pdf").data
    assert svg.startswith(b"<svg") or svg.startswith(b"<?xml")
    assert pdf.startswith(b"%PDF")
    assert b"/Length" in pdf or b"stream" in pdf
    (tmp_path / "hatch.svg").write_bytes(svg)
    (tmp_path / "hatch.pdf").write_bytes(pdf)
    # One translucent atom: the clipped sections keep the vector export small.
    assert len(svg) < 400_000
    assert len(pdf) < 200_000


def _front_and_back_samples(displacement, view):
    """Sample the section that faces the camera most, away from its axes.

    An edge-on section projects its back half onto the same diameter as the
    front half. The most face-on section separates those two curves.
    """
    lengths, axes = ellipsoid_principal_axes(displacement, probability=0.5)
    direction = _unit(view)
    view_local = axes.T @ direction
    best = None
    best_weight = -1.0
    for first, second in ((0, 1), (1, 2), (2, 0)):
        normal = 3 - first - second
        weight = abs(float(view_local[normal]))
        if weight > best_weight:
            best_weight = weight
            best = (first, second)
    first, second = best
    coeff_a = lengths[second] * view_local[first]
    coeff_b = lengths[first] * view_local[second]
    phi = math.atan2(float(coeff_b), float(coeff_a))
    front = _section_arc(lengths, axes, first, second, phi, 0.0)
    back = _section_arc(lengths, axes, first, second, phi, math.pi)
    return front, back


def _section_arc(lengths, axes, first, second, phi, offset):
    angles = phi + offset + np.linspace(-1.15, 1.15, 9)
    local = np.zeros((len(angles), 3))
    local[:, first] = np.cos(angles)
    local[:, second] = np.sin(angles)
    keep = np.minimum(np.abs(local[:, first]), np.abs(local[:, second])) > 0.12
    return (local[keep] * lengths) @ axes.T


def _samples_away_from_segments(transform, points, segments, *, min_pixels: float):
    """Keep world points whose screen position is clear of ``segments``."""
    screen_segments = np.asarray(
        [transform.project_world(segment).xy for segment in segments],
        dtype=float,
    )
    projected = transform.project_world(points).xy
    kept = [
        point
        for point, screen_point in zip(points, projected)
        if _point_segments_distance(screen_point, screen_segments) > min_pixels
    ]
    if not kept:
        return np.zeros((0, 3))
    return np.asarray(kept, dtype=float)


def _point_segments_distance(point, screen_segments: np.ndarray) -> float:
    target = np.asarray(point, dtype=float)
    start = screen_segments[:, 0, :]
    end = screen_segments[:, 1, :]
    span = end - start
    denominator = np.sum(span * span, axis=1)
    safe = np.maximum(denominator, 1e-12)
    parameter = np.clip(np.sum((target - start) * span, axis=1) / safe, 0.0, 1.0)
    closest = start + parameter[:, None] * span
    distance = np.linalg.norm(closest - target, axis=1)
    distance[denominator < 1e-12] = np.linalg.norm(
        start[denominator < 1e-12] - target, axis=1
    )
    return float(np.min(distance))


def _distance_to_screen_pieces(point, pieces) -> float:
    best = float("inf")
    target = np.asarray(point, dtype=float)
    for piece in pieces:
        start = np.asarray(piece.start, dtype=float)
        end = np.asarray(piece.end, dtype=float)
        span = end - start
        denominator = float(span @ span)
        if denominator < 1e-12:
            best = min(best, float(np.linalg.norm(target - start)))
            continue
        parameter = float(np.clip(((target - start) @ span) / denominator, 0.0, 1.0))
        closest = start + parameter * span
        best = min(best, float(np.linalg.norm(target - closest)))
    return best


def _neighborhood_darkness(rgba, transform, points) -> float:
    projected = transform.project_world(points)
    darkness = []
    height, width = rgba.shape[:2]
    for xy in projected.xy:
        x_index = int(round(float(xy[0])))
        y_index = int(round(float(xy[1])))
        best = 0.0
        for y_value in range(y_index - 2, y_index + 3):
            for x_value in range(x_index - 2, x_index + 3):
                if not (0 <= x_value < width and 0 <= y_value < height):
                    continue
                pixel = rgba[y_value, x_value]
                best = max(best, 255.0 - float(np.min(pixel[:3])))
        darkness.append(best)
    return float(np.median(darkness))
