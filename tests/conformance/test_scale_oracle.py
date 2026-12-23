"""The oracle reproduces the numbers stated in issue #427 and basic optics."""

from __future__ import annotations

import math

import numpy as np
import pytest

from tests.conformance.fixtures import CANONICAL, CASES_BY_ID, ROTATED_YAW_DEG
from tests.conformance.oracle import (
    OracleCamera,
    cylinder_width_at,
    expected_for,
    silhouette_box,
    sphere_silhouette,
)


@pytest.mark.parametrize(
    ("case_id", "separation", "diameter", "bond", "cell"),
    [
        ("base_40", 80.0, 32.0, 8.0, 60.0),
        ("zoom_in_80", 160.0, 64.0, 16.0, 120.0),
        ("zoom_out_20", 40.0, 16.0, 4.0, 30.0),
        ("extreme_4", 8.0, 3.2, 0.8, 6.0),
        ("extreme_400", 800.0, 320.0, 80.0, 600.0),
    ],
)
def test_issue_numbers(case_id, separation, diameter, bond, cell):
    case = CASES_BY_ID[case_id]
    expected = expected_for(case.camera(), case.fixture)
    assert expected.separation_px == pytest.approx(separation, rel=1e-6)
    assert expected.atom_diameter_px == pytest.approx((diameter, diameter), rel=1e-5)
    assert expected.bond_width_px == pytest.approx(bond, rel=1e-9)
    assert expected.cell_edge_px == pytest.approx(cell, rel=1e-9)


def test_rotation_foreshortens_separation_only():
    expected = expected_for(CASES_BY_ID["rotated_40"].camera(), CANONICAL)
    assert expected.separation_px == pytest.approx(80.0 * math.cos(math.radians(ROTATED_YAW_DEG)), rel=1e-6)
    assert expected.atom_diameter_px[0] == pytest.approx(32.0, rel=1e-5)
    assert expected.bond_width_px == pytest.approx(8.0)
    assert expected.cell_edge_px == pytest.approx(60.0)


def test_perspective_matches_the_tangent_cone():
    camera = CASES_BY_ID["perspective_40"].camera()
    centre = np.asarray(camera.target) + np.array([0.0, 0.0, 0.0])
    radius = 0.4
    height = silhouette_box(sphere_silhouette(camera, centre, radius))[3]
    # On axis: diameter 2 f r / sqrt(D^2 - r^2).
    distance = camera.distance
    assert height == pytest.approx(2.0 * camera.focal_px * radius / math.sqrt(distance**2 - radius**2), rel=1e-5)
    width = cylinder_width_at(camera, centre, (1.0, 0.0, 0.0), 0.1)
    assert width == pytest.approx(2.0 * camera.focal_px * 0.1 / math.sqrt(distance**2 - 0.01), rel=1e-9)
    # Off-axis spheres look larger than the on-axis one at the same depth.
    expected = expected_for(camera, CANONICAL)
    assert expected.atom_diameter_px[0] > height


def test_projection_is_independent_of_the_scale_parameterisation():
    camera = OracleCamera((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, 1.0, 0.0), 50.0, 100, 100)
    xy = camera.project([[1.0, 2.0, 7.0]])[0]
    assert xy == pytest.approx([50.0 + 50.0, 50.0 - 100.0])
