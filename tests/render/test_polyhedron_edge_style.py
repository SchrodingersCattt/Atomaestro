"""Facet grouping and edge styling for CPU polyhedron overlays."""

from __future__ import annotations

import math

import numpy as np
import pytest

from mat_viewer.render.camera import CameraTransform
from mat_viewer.render.contracts import CameraSpec, LinePrimitive, TriangleMeshPrimitive
from mat_viewer.render.cpu.raster_lines import rasterize_lines
from mat_viewer.render.facets import polyhedron_facets
from mat_viewer.render.mesh_overlays import polyhedron_edge_style, polyhedron_primitives

# A cube with one corner pulled outward, triangulated the way a convex hull
# does it: twelve triangles, so six of the eighteen mesh edges are diagonals.
CUBE = np.asarray(
    [
        [0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0],
        [0, 0, 1], [1, 0, 1], [1.08, 1.08, 1.08], [0, 1, 1],
    ],
    dtype=float,
)
TRIANGLES = [
    [0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7],
    [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5],
    [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7],
]
# The same topology with the corner back in place: every facet exactly flat.
SQUARE_CUBE = CUBE.copy()
SQUARE_CUBE[6] = [1.0, 1.0, 1.0]
TETRAHEDRON = [[1, 1, 1], [1, -1, -1], [-1, 1, -1], [-1, -1, 1]]
TETRAHEDRON_FACES = [[0, 1, 2], [0, 3, 1], [0, 2, 3], [1, 3, 2]]


def _prism(sides: int):
    """A regular prism with triangulated walls and polygon caps."""
    angles = 2.0 * math.pi * np.arange(sides) / sides
    ring = np.column_stack((np.cos(angles), np.sin(angles)))
    vertices = np.vstack(
        (np.column_stack((ring, -np.ones(sides))), np.column_stack((ring, np.ones(sides))))
    )
    faces = []
    for index in range(sides):
        following = (index + 1) % sides
        faces.append([index, following, sides + following])
        faces.append([index, sides + following, sides + index])
    faces.append(list(range(sides)))
    faces.append(list(range(sides, 2 * sides)))
    return vertices, faces


def _rotation(seed: int) -> np.ndarray:
    matrix, _ = np.linalg.qr(np.random.default_rng(seed).normal(size=(3, 3)))
    return matrix * np.sign(np.linalg.det(matrix))


def _scene(**style):
    return {
        "polyhedra": [
            {
                "vertices": CUBE,
                "faces": TRIANGLES,
                "color": "#6699cc",
                "opacity": 1.0,
                "edge_opacity": 1.0,
                **style,
            }
        ]
    }


def _assert_flat(vertices, faces, angle):
    groups, normals, _ = polyhedron_facets(vertices, faces, feature_angle=angle)
    points = np.asarray(vertices, dtype=float)
    assert np.allclose(np.linalg.norm(normals, axis=1), 1.0)
    for group, normal in zip(groups, normals):
        for face in group:
            corners = points[faces[face]]
            own = np.cross(corners[1] - corners[0], corners[2] - corners[0])
            own /= np.linalg.norm(own)
            # acos near 1 amplifies rounding to about 1e-6 degrees.
            assert math.degrees(math.acos(min(1.0, abs(float(own @ normal))))) < angle + 1e-4


def test_distorted_cube_groups_into_six_facets_and_twelve_edges():
    groups, normals, edges = polyhedron_facets(CUBE, TRIANGLES, feature_angle=30.0)

    assert sorted(len(group) for group in groups) == [2] * 6
    assert len(edges) == 12
    assert np.allclose(np.linalg.norm(normals, axis=1), 1.0)
    outward = [
        normal @ (CUBE[TRIANGLES[group[0]]].mean(axis=0) - CUBE.mean(axis=0))
        for group, normal in zip(groups, normals)
    ]
    assert min(outward) > 0.0


@pytest.mark.parametrize("sides", [8, 16, 32])
def test_prism_walls_are_not_chained_into_one_facet(sides):
    # Neighbouring walls bend by 360/sides degrees, below the threshold, but the
    # walls as a whole close into a ring with no flat normal.
    vertices, faces = _prism(sides)

    groups, normals, edges = polyhedron_facets(vertices, faces, feature_angle=50.0)

    assert len(groups) <= sides + 2
    assert all(len(group) < 2 * sides for group in groups)
    assert np.allclose(np.linalg.norm(normals, axis=1), 1.0)
    _assert_flat(vertices, faces, 50.0)


def test_sixteen_sided_prism_keeps_each_wall_at_thirty_degrees():
    vertices, faces = _prism(16)

    groups, _, edges = polyhedron_facets(vertices, faces, feature_angle=30.0)

    assert sorted(len(group) for group in groups) == [1, 1] + [2] * 16
    assert len(edges) == 16 + 2 * 16


def test_wide_angle_on_a_cube_still_gives_six_facets():
    # Every neighbour pair bends by 90 degrees, below 100, yet the shell is closed.
    groups, normals, edges = polyhedron_facets(SQUARE_CUBE, TRIANGLES, feature_angle=100.0)

    assert sorted(len(group) for group in groups) == [2] * 6
    assert len(edges) == 12
    assert np.allclose(np.abs(normals).max(axis=1), 1.0)


@pytest.mark.parametrize("angle", [0.0, 30.0, 100.0, 179.0])
def test_every_facet_is_flat_within_the_angle(angle):
    _assert_flat(CUBE, TRIANGLES, angle)
    vertices, faces = _prism(12)
    _assert_flat(vertices, faces, angle)


@pytest.mark.parametrize("seed", range(5))
def test_zero_feature_angle_merges_nothing_on_a_rotated_cube(seed):
    rotated = SQUARE_CUBE @ _rotation(seed).T + [3.0, -2.0, 7.0]

    groups, _, edges = polyhedron_facets(rotated, TRIANGLES, feature_angle=0.0)

    assert len(groups) == 12
    assert len(edges) == 18


@pytest.mark.parametrize("seed", range(5))
@pytest.mark.parametrize("angle", [10.0, 30.0, 100.0])
def test_facets_do_not_depend_on_pose_or_labels(seed, angle):
    vertices, faces = _prism(16)
    rng = np.random.default_rng(seed)
    relabel = rng.permutation(len(vertices))
    order = rng.permutation(len(faces))
    moved = np.empty_like(vertices)
    moved[relabel] = vertices @ _rotation(seed).T + rng.normal(size=3)
    shuffled = [[int(relabel[index]) for index in faces[face]] for face in order]

    reference, _, reference_edges = polyhedron_facets(vertices, faces, feature_angle=angle)
    groups, _, edges = polyhedron_facets(moved, shuffled, feature_angle=angle)

    original = {frozenset(group) for group in reference}
    mapped = {frozenset(int(order[face]) for face in group) for group in groups}
    assert mapped == original
    inverse = np.argsort(relabel)
    assert sorted(
        tuple(sorted((int(inverse[a]), int(inverse[b])))) for a, b in edges
    ) == reference_edges


def test_sharp_shell_is_not_merged():
    # Outward normals of a regular tetrahedron are 109.5 degrees apart.
    groups, _, edges = polyhedron_facets(
        TETRAHEDRON, TETRAHEDRON_FACES, feature_angle=80.0
    )

    assert len(groups) == 4
    assert len(edges) == 6


@pytest.mark.parametrize("angle", [-1.0, 180.0, float("nan")])
def test_feature_angle_is_bounded(angle):
    with pytest.raises(ValueError, match="feature_angle"):
        polyhedron_facets(CUBE, TRIANGLES, feature_angle=angle)


@pytest.mark.parametrize(
    ("faces", "message"),
    [
        ([], "at least one face"),
        ([[0, 1]], "three vertices"),
        ([[0, 1, 9]], "out-of-range"),
        ([[0, 1, 2.5]], "integers"),
        ([[0, True, 2]], "integers"),
        ([[0, 1, 1]], "zero area"),
    ],
)
def test_face_list_contract(faces, message):
    with pytest.raises(ValueError, match=message):
        polyhedron_facets(CUBE, faces, feature_angle=10.0)


def test_styled_overlay_draws_facet_edges_with_requested_stroke():
    mesh, lines = polyhedron_primitives(
        _scene(feature_angle=30.0, edge_width=4.0, edge_color="#112233"), None
    )

    assert isinstance(mesh, TriangleMeshPrimitive)
    assert isinstance(lines, LinePrimitive)
    assert len(lines.segments) == 12
    assert lines.width_px == 4.0
    assert lines.rgba == pytest.approx((0x11 / 255, 0x22 / 255, 0x33 / 255, 1.0))
    assert lines.metadata["stroke_depth_offset"] is True
    # Both triangles of a facet share one shading normal.
    per_triangle = mesh.vertex_normals.reshape(-1, 3, 3)[:, 0]
    assert len(np.unique(np.round(per_triangle, 9), axis=0)) == 6


def test_zero_edge_width_hides_edges_explicitly():
    primitives = polyhedron_primitives(_scene(edge_width=0), None)

    assert [type(item) for item in primitives] == [TriangleMeshPrimitive]


@pytest.mark.parametrize(
    ("style", "message"),
    [
        ({"edge_width": -1.0}, "edge_width"),
        ({"edge_width": float("nan")}, "edge_width"),
        ({"edge_width": float("inf")}, "edge_width"),
        ({"edge_width": True}, "edge_width"),
        ({"edge_width": "2"}, "edge_width"),
        ({"edge_color": "not-a-colour"}, "edge_color"),
        ({"edge_color": (2.0, 0.0, 0.0)}, "edge_color"),
        ({"feature_angle": 180.0}, "feature_angle"),
        ({"feature_angle": float("nan")}, "feature_angle"),
    ],
)
def test_invalid_style_is_rejected_before_drawing(style, message):
    with pytest.raises(ValueError, match=message):
        polyhedron_edge_style(style)
    with pytest.raises(ValueError, match=message):
        polyhedron_primitives(_scene(**style), None)


def test_style_defaults():
    assert polyhedron_edge_style({"opacity": 0.5}) is None
    assert polyhedron_edge_style({"edge_color": "#000"}) == {
        "edge_width": 1.0,
        "edge_color": (0.0, 0.0, 0.0, 1.0),
        "feature_angle": 0.0,
    }


@pytest.mark.parametrize("backend", ["gpu", "plotly", "matplotlib"])
def test_backends_without_edge_styling_reject_it(backend):
    with pytest.raises(ValueError, match="CPU renderer"):
        polyhedron_primitives(_scene(edge_width=2.0), None, backend=backend)
    # Unstyled overlays still compile for every backend.
    assert polyhedron_primitives(_scene(), None, backend=backend)


def test_overlay_without_style_keys_is_unchanged():
    mesh, lines = polyhedron_primitives(_scene(), None)

    assert mesh.vertex_normals is None
    assert len(lines.segments) == 18
    assert lines.width_px == 1.0
    assert "stroke_depth_offset" not in lines.metadata


def test_web_spec_edge_width_does_not_restyle_the_export():
    overlay = {"shell_coords": CUBE, "hull": {"simplices": TRIANGLES}}
    topology = {"spec_results": [{"edge_width": 3.0, "overlays": [overlay]}]}

    _, lines = polyhedron_primitives({}, topology)

    assert lines.width_px == 1.0


def _draw_line(occluder_depth, *, styled, projection="orthographic"):
    """Draw a 4 px opaque line at depth 10 over a pre-filled depth buffer."""
    spec = CameraSpec(
        position=(0.0, 0.0, 10.0),
        target=(0.0, 0.0, 0.0),
        up=(0.0, 1.0, 0.0),
        projection=projection,
        ortho_scale=5.0,
        fov_y_deg=53.13010235415598,
    )
    transform = CameraTransform(spec, 100, 100)
    color = np.zeros((100, 100, 4))
    z_buffer = np.full((100, 100), float(occluder_depth))
    order = np.full((100, 100), np.iinfo(np.int64).max, dtype=np.int64)
    line = LinePrimitive(
        semantic_id="edge",
        segments=np.asarray([[[-3.0, 0.0, 0.0], [3.0, 0.0, 0.0]]]),
        rgba=(1.0, 0.0, 0.0, 1.0),
        width_px=4.0,
        metadata={"stroke_depth_offset": True} if styled else {},
    )
    rasterize_lines(line, transform, color, z_buffer, order, {}, 0, width_scale=1)
    return int((color[..., 0] > 0.5).sum())


@pytest.mark.parametrize("projection", ["orthographic", "perspective"])
def test_stroke_offset_is_its_own_half_width(projection):
    # One pixel is 0.1 world units at depth 10, so a 4 px stroke reaches 0.2
    # toward the camera: a face 0.1 in front (the faces at the edge) does not
    # clip it, an atom 0.5 in front still hides it.
    assert _draw_line(9.9, styled=True, projection=projection) > 0
    assert _draw_line(9.5, styled=True, projection=projection) == 0
    assert _draw_line(9.9, styled=False, projection=projection) == 0
    assert _draw_line(np.inf, styled=True, projection=projection) == _draw_line(
        np.inf, styled=False, projection=projection
    )
