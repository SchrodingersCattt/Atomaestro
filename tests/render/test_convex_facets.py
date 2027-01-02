"""Convex culling in the vector painter never changes what is visible."""

import numpy as np
import pytest
from scipy.spatial import ConvexHull

from mat_viewer.render.cpu.convex_facets import convex_solid, shadowed_triangles

DEPTH = {"near": 0.1, "far": 100.0}


def _ball(center, radius, count=60, seed=0):
    points = np.random.default_rng(seed).normal(size=(count, 3))
    points /= np.linalg.norm(points, axis=1)[:, None]
    return np.asarray(center) + radius * points, ConvexHull(points).simplices


def _solid(vertices, triangles, perspective):
    return convex_solid(vertices, triangles, perspective=perspective, **DEPTH)


def _ray_hits(eye, direction, triangle):
    matrix = np.column_stack((direction, triangle[0] - triangle[1], triangle[0] - triangle[2]))
    if abs(np.linalg.det(matrix)) < 1e-14:
        return None
    distance, u, v = np.linalg.solve(matrix, triangle[0] - eye)
    return distance if u >= 0 and v >= 0 and u + v <= 1 else None


@pytest.mark.parametrize("perspective", [True, False])
def test_shadow_agrees_with_ray_casting(perspective):
    front, faces = _ball((0.0, 0.0, -5.0), 1.0)
    solid = _solid(front, faces, perspective)
    rng = np.random.default_rng(4)
    corners = rng.uniform((-2.5, -2.5, -9.0), (2.5, 2.5, -2.0), size=(400, 1, 3))
    vertices = (corners + rng.normal(scale=0.05, size=(400, 3, 3))).reshape(-1, 3)
    triangles = np.arange(1200).reshape(-1, 3)

    hidden = shadowed_triangles(vertices, triangles, [solid], perspective=perspective)

    expected = []
    for triangle in vertices.reshape(-1, 3, 3):
        covered = []
        for point in triangle:
            eye = np.zeros(3) if perspective else np.array([point[0], point[1], 0.0])
            hits = [_ray_hits(eye, point - eye, front[face]) for face in faces]
            covered.append(any(hit is not None and hit < 1.0 for hit in hits))
        expected.append(all(covered))
    assert 10 < sum(expected) < 390
    assert hidden.tolist() == expected


@pytest.mark.parametrize("perspective", [True, False])
def test_facing_facets_are_the_visible_half(perspective):
    vertices, faces = _ball((1.5, -0.5, -4.0), 0.7)
    solid = _solid(vertices, faces, perspective)
    for face, facing in zip(faces, solid.facing):
        middle = vertices[face].mean(axis=0)
        eye = np.zeros(3) if perspective else np.array([middle[0], middle[1], 0.0])
        hits = [_ray_hits(eye, middle - eye, vertices[other]) for other in faces]
        nearest = min(hit for hit in hits if hit is not None)
        assert facing == (nearest > 1.0 - 1e-9)


def test_a_solid_never_hides_its_own_near_side():
    vertices, faces = _ball((0.0, 0.0, -5.0), 1.0)
    solid = _solid(vertices, faces, True)
    hidden = shadowed_triangles(vertices, faces, [solid], perspective=True)
    assert not np.any(hidden & solid.facing)


def test_open_concave_and_clipped_meshes_take_the_general_path():
    vertices, faces = _ball((0.0, 0.0, -5.0), 1.0)
    assert _solid(vertices, faces[1:], True) is None
    dented = vertices.copy()
    dented[0] = (0.0, 0.0, -5.0)
    assert _solid(dented, faces, True) is None
    assert _solid(vertices + (0.0, 0.0, 4.5), faces, True) is None
