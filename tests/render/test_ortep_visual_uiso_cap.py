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

from io import BytesIO
import json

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

@pytest.mark.parametrize(
    ("mode", "radius", "expected_u"),
    [
        ("crystallographic", None, 0.20),
        ("visual_clamped", None, 0.025),
        ("fixed_hydrogen_radius", 0.4, None),
    ],
)
def test_mesh_flat_and_plan_use_the_same_resolved_radius(mode, radius, expected_u):
    import matplotlib.pyplot as plt
    from mat_viewer.ortep import ortep_atom_billboard_traces, ortep_atom_mesh_traces, render_ortep_flat

    atom = _atom("D", 0.2)
    style = {"ortep_adp_mode": mode, "ortep_hydrogen_radius": radius, "ortep_probability": 0.9}
    expected = radius if radius is not None else ellipsoid_principal_axes(np.eye(3) * expected_u, probability=0.9)[0][0]
    lengths, drawn = _render(atom, **style)
    np.testing.assert_allclose(lengths, expected)
    assert drawn == pytest.approx(expected)
    for trace_fn in (ortep_atom_mesh_traces, ortep_atom_billboard_traces):
        trace = trace_fn(_scene(atom), style)[0]
        assert np.linalg.norm(np.column_stack([trace.x, trace.y, trace.z]), axis=1).max() == pytest.approx(expected)
    figure = render_ortep_flat(_scene(atom), style)
    try:
        assert figure.axes[0].patches[0].width / 2 == pytest.approx(expected)
    finally:
        plt.close(figure)
    assert atom["uiso"] == 0.2


def test_crystallographic_mode_preserves_anisotropy_and_small_hydrogens():
    from mat_viewer.ortep import render_ortep_flat
    import matplotlib.pyplot as plt

    style = {"ortep_adp_mode": "crystallographic", "min_atom_radius": 0.5}
    matrix = np.diag([0.004, 0.001, 0.002])
    atom = _atom("H", matrix.copy())
    lengths, _ = _render(atom, **style)
    np.testing.assert_allclose(lengths, _expected_lengths(matrix))
    figure = render_ortep_flat(_scene(atom), style)
    try:
        ellipse = figure.axes[0].patches[0]
        np.testing.assert_allclose([ellipse.width / 2, ellipse.height / 2], lengths[[0, 2]])
    finally:
        plt.close(figure)
    np.testing.assert_array_equal(atom["U"], matrix)
    heavy = _atom("F", 0.22)
    np.testing.assert_allclose(_render(heavy, **style)[0], _expected_lengths(np.eye(3) * 0.22))


def test_fixed_radius_can_display_hydrogen_without_a_measured_adp():
    from mat_viewer.ortep import ortep_atom_mesh_traces

    atom = _atom("H", 0.2)
    del atom["uiso"]
    style = {"ortep_adp_mode": "fixed_hydrogen_radius", "ortep_hydrogen_radius": 0.35}
    np.testing.assert_allclose(_render(atom, **style)[0], 0.35)
    trace = ortep_atom_mesh_traces(_scene(atom), style)[0]
    assert max(trace.x) == pytest.approx(0.35)


@pytest.mark.parametrize(("mode", "radius"), [
    ("fixed_hydrogen_radius", None), ("crystallographic", 0.3), ("visual_clamped", 0.3),
    ("unknown", None), ("fixed_hydrogen_radius", np.nan),
])
def test_invalid_display_policies_are_rejected(mode, radius):
    from mat_viewer.render.contracts import RenderSpec

    with pytest.raises(ValueError, match="ortep_"):
        RenderSpec(ortep_adp_mode=mode, ortep_hydrogen_radius=radius)


@pytest.mark.parametrize("mode", ["visual_clamped", "crystallographic", "fixed_hydrogen_radius"])
def test_export_receipt_and_png_file_record_resolved_policy(mode):
    from PIL import Image
    from mat_viewer import render

    plan = prepare_render(
        _scene(_atom("H", 0.2)),
        render={"representation": "ortep", "ortep_adp_mode": mode, "width": 64, "height": 64,
                "ortep_hydrogen_radius": 0.4 if mode == "fixed_hydrogen_radius" else None},
    )
    result = render(plan)
    with Image.open(BytesIO(result.data)) as image:
        exported = json.loads(image.info["Description"])["ortep_adp"]
    assert exported == result.metadata["ortep_adp"] == plan.metadata["ortep_adp"]
    assert exported["mode"] == mode
    assert exported["probability"] == 0.5
    if mode == "visual_clamped":
        assert exported["largest_eigenvalue_ceiling_A2"]["H"] == 0.025
    if mode == "fixed_hydrogen_radius":
        assert exported["fixed_hydrogen_radius_A"] == 0.4


def test_flat_publication_pdf_and_receipt_use_the_same_policy(tmp_path):
    from mat_viewer.render.api import render

    result = render(
        _scene(_atom("H", 0.2)),
        {"style": "ortep", "material": "flat", "ortep_adp_mode": "crystallographic"},
    )
    path = tmp_path / "thermal-ellipsoids.pdf"
    result.save(path)
    assert result.ortep_adp == {"mode": "crystallographic", "probability": 0.5}
    assert b"/Subject" in path.read_bytes()
    assert b'"mode": "crystallographic"' in path.read_bytes()
