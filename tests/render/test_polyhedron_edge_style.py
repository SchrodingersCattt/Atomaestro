"""Facet grouping and edge styling for CPU polyhedron overlays."""

from __future__ import annotations

import json

import numpy as np
import pytest

from mat_viewer.agent_topology import parse_polyhedron_specs
from mat_viewer.render.contracts import LinePrimitive, TriangleMeshPrimitive
from mat_viewer.render.geometry import polyhedron_facets
from mat_viewer.render.mesh_overlays import polyhedron_primitives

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
TETRAHEDRON = [[1, 1, 1], [1, -1, -1], [-1, 1, -1], [-1, -1, 1]]
TETRAHEDRON_FACES = [[0, 1, 2], [0, 3, 1], [0, 2, 3], [1, 3, 2]]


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


def test_zero_feature_angle_keeps_every_triangle_edge():
    groups, _, edges = polyhedron_facets(CUBE, TRIANGLES, feature_angle=0.0)

    assert len(groups) == 12
    assert len(edges) == 18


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


def test_styled_overlay_draws_facet_edges_with_requested_stroke():
    mesh, lines = polyhedron_primitives(
        _scene(feature_angle=30.0, edge_width=4.0, edge_color="#112233"), None
    )

    assert isinstance(mesh, TriangleMeshPrimitive)
    assert isinstance(lines, LinePrimitive)
    assert len(lines.segments) == 12
    assert lines.width_px == 4.0
    assert lines.rgba == pytest.approx((0x11 / 255, 0x22 / 255, 0x33 / 255, 1.0))
    assert lines.metadata["depth_bias"] > 0.0
    # Both triangles of a facet share one shading normal.
    per_triangle = mesh.vertex_normals.reshape(-1, 3, 3)[:, 0]
    assert len(np.unique(np.round(per_triangle, 9), axis=0)) == 6


def test_overlay_without_style_keys_is_unchanged():
    mesh, lines = polyhedron_primitives(_scene(), None)

    assert mesh.vertex_normals is None
    assert len(lines.segments) == 18
    assert lines.width_px == 1.0
    assert "depth_bias" not in lines.metadata


def test_web_spec_edge_width_does_not_restyle_the_export():
    overlay = {"shell_coords": CUBE, "hull": {"simplices": TRIANGLES}}
    topology = {"spec_results": [{"edge_width": 3.0, "overlays": [overlay]}]}

    _, lines = polyhedron_primitives({}, topology)

    assert lines.width_px == 1.0


def test_cli_spec_carries_only_the_style_it_sets():
    base = {"center": "C", "ligand": "H", "level": "atom"}
    plain, styled = parse_polyhedron_specs(
        [
            json.dumps(base),
            json.dumps({**base, "edge_width": 3, "feature_angle": 40}),
        ]
    )

    assert "edge_style" not in plain
    assert styled["edge_style"] == {"edge_width": 3.0, "feature_angle": 40.0}


@pytest.mark.parametrize(
    "extra",
    [{"edge_width": -1}, {"feature_angle": 180}, {"edge_color": ""}],
)
def test_cli_spec_rejects_invalid_style(extra):
    spec = {"center": "C", "ligand": "H", "level": "atom", **extra}
    with pytest.raises(ValueError, match="polyhedron 1"):
        parse_polyhedron_specs([json.dumps(spec)])
