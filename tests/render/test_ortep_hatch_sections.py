"""ORTEP hatch lines are principal sections plus one bounded octant."""

from __future__ import annotations

import numpy as np

from mat_viewer.render.geometry import (
    ellipsoid_hatch_primitive,
    ellipsoid_principal_axes,
)


def _local_coordinates(points: np.ndarray, displacement: np.ndarray) -> np.ndarray:
    lengths, axes = ellipsoid_principal_axes(displacement, probability=0.5)
    return (np.asarray(points, dtype=float) @ axes) / lengths


def test_hatch_sections_are_closed_and_the_octant_stays_inside_them():
    displacement = np.diag([0.20, 0.05, 0.02])
    view = np.array([1.0, 0.2, 0.3])
    primitive = ellipsoid_hatch_primitive(
        "hatch",
        (0.0, 0.0, 0.0),
        displacement,
        view,
        line_count=4,
        arc_samples=16,
    )

    assert primitive.depth_test is True
    assert primitive.metadata["kind"] == "ortep_hatch"
    scaled = _local_coordinates(primitive.segments.reshape(-1, 3), displacement)
    on_section = np.min(np.abs(scaled), axis=1) < 1e-6
    interior = np.min(np.abs(scaled), axis=1) > 1e-3

    assert on_section.any()
    assert interior.any()
    for axis in range(3):
        pair = [index for index in range(3) if index != axis]
        quad = scaled[on_section & (np.abs(scaled[:, axis]) < 1e-6)][:, pair]
        assert len(quad) >= 8
        assert np.any(quad[:, 0] > 0.9)
        assert np.any(quad[:, 0] < -0.9)
        assert np.any(quad[:, 1] > 0.9)
        assert np.any(quad[:, 1] < -0.9)

    inside = scaled[interior]
    assert np.all(inside[:, 0] > 0.0)
    assert np.all(inside[:, 1] > 0.0)
    assert np.all(inside[:, 2] > 0.0)
    radii = np.linalg.norm(inside, axis=1)
    assert np.allclose(radii, 1.003, atol=1e-6)
