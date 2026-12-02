"""ORTEP display ceilings for inflated ADPs.

Hydrogen Uiso values near 0.05-0.25 Å² are common for riding models and for
CIFs that encode disorder by inflating Uiso. Drawing those values at the
50% probability scale makes the white spheres larger than the carbon and
nitrogen ellipsoids. The same missing ceiling used to enlarge any other
atom whose largest eigenvalue exceeded the non-hydrogen limit, including a
flattened terminal ellipsoid. Eigenvalues already inside the ceiling must
keep the crystallographic probability scale.
"""

from __future__ import annotations

import numpy as np
import pytest

from mat_viewer.render.geometry import ellipsoid_principal_axes
from mat_viewer.render.ortep_policy import (
    DEFAULT_MAX_ORTEP_UISO,
    MAX_ORTEP_UISO_BY_ELEMENT,
    cap_visual_displacement,
)
from mat_viewer.render.planning import prepare_render


def _scene(*atoms):
    return {"draw_atoms": list(atoms), "bonds": []}


def _atom(element, displacement, *, uiso=None):
    atom = {
        "elem": element,
        "label": f"{element}1",
        "cart": [0.0, 0.0, 0.0],
        "color": "#888888",
    }
    if isinstance(displacement, np.ndarray) and displacement.shape == (3, 3):
        atom["U"] = displacement
        atom["uiso"] = float(uiso if uiso is not None else np.trace(displacement) / 3.0)
    else:
        atom["uiso"] = float(displacement)
    return atom


def _render(atom, **render):
    plan = prepare_render(
        _scene(atom),
        render={"representation": "ortep", "show_cell": False, **render},
    )
    primitive = next(
        item for item in plan.primitives if str(item.semantic_id).startswith("atom:")
    )
    lengths = np.asarray(primitive.metadata["_raster_lengths"], dtype=float)
    center = np.asarray(primitive.metadata["_raster_center"], dtype=float)
    drawn = np.linalg.norm(primitive.vertices - center, axis=1).max()
    return lengths, drawn


def _expected_lengths(displacement):
    lengths, _axes = ellipsoid_principal_axes(displacement, probability=0.5)
    return np.asarray(lengths, dtype=float)


def test_inflated_hydrogen_uiso_is_capped_below_a_normal_carbon():
    hydrogen, hydrogen_drawn = _render(_atom("H", 0.20))
    carbon, _carbon_drawn = _render(_atom("C", 0.04))
    ceiling = MAX_ORTEP_UISO_BY_ELEMENT["H"]
    expected = _expected_lengths(np.eye(3) * ceiling)

    assert hydrogen == pytest.approx(expected)
    assert hydrogen_drawn == pytest.approx(float(expected[0]))
    assert float(hydrogen.max()) < float(carbon.max())
    uncapped = _expected_lengths(np.eye(3) * 0.20)
    assert float(hydrogen.max()) < 0.5 * float(uncapped.max())


def test_deuterium_uses_the_hydrogen_ceiling():
    lengths, _drawn = _render(_atom("D", 0.18))
    expected = _expected_lengths(np.eye(3) * MAX_ORTEP_UISO_BY_ELEMENT["D"])
    assert lengths == pytest.approx(expected)


def test_normal_carbon_ellipsoid_is_not_rescaled():
    displacement = np.diag([0.050, 0.040, 0.030])
    lengths, drawn = _render(_atom("C", displacement))
    expected = _expected_lengths(displacement)
    assert lengths == pytest.approx(expected)
    assert drawn == pytest.approx(float(expected[0]))


def test_oversized_non_hydrogen_ellipsoid_keeps_its_axis_ratios():
    displacement = np.diag([0.20, 0.05, 0.02])
    lengths, _drawn = _render(_atom("F", displacement))
    capped = cap_visual_displacement(displacement, "F")
    eigenvalues = np.linalg.eigvalsh(capped)
    assert float(eigenvalues.max()) == pytest.approx(DEFAULT_MAX_ORTEP_UISO)
    assert lengths == pytest.approx(_expected_lengths(capped))
    assert float(lengths[0] / lengths[2]) == pytest.approx(
        np.sqrt(0.20 / 0.02)
    )


def test_explicit_hydrogen_radius_bypasses_the_ceiling():
    lengths, drawn = _render(
        _atom("H", 0.25),
        ortep_hydrogen_radius=0.40,
    )
    assert float(lengths.max()) == pytest.approx(0.40, abs=1.0e-6)
    assert drawn == pytest.approx(0.40, abs=5.0e-4)
