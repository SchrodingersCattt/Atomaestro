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
    # The cap applies to H/D only under the explicit visual_clamped mode; the
    # unset default draws H/D at a fixed display radius instead.
    hydrogen, hydrogen_drawn = _render(_atom("H", 0.20), ortep_adp_mode="visual_clamped")
    carbon, _carbon_drawn = _render(_atom("C", 0.04))
    ceiling = MAX_ORTEP_UISO_BY_ELEMENT["H"]
    expected = _expected_lengths(np.eye(3) * ceiling)

    assert hydrogen == pytest.approx(expected)
    assert hydrogen_drawn == pytest.approx(float(expected[0]))
    assert float(hydrogen.max()) < float(carbon.max())
    uncapped = _expected_lengths(np.eye(3) * 0.20)
    assert float(hydrogen.max()) < 0.5 * float(uncapped.max())


def test_deuterium_uses_the_hydrogen_ceiling():
    lengths, _drawn = _render(_atom("D", 0.18), ortep_adp_mode="visual_clamped")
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
    mesh = ortep_atom_mesh_traces(_scene(atom), style)[0]
    assert np.linalg.norm(np.column_stack([mesh.x, mesh.y, mesh.z]), axis=1).max() == pytest.approx(expected)
    # The default flat contour is the 2D probability factor. A fixed display
    # radius is that radius on every figure. k_3D is the explicit silhouette.
    from mat_viewer.ortep.core import _probability_scale

    if radius is None:
        ratio = _probability_scale(0.9, dimensions=2) / _probability_scale(0.9, dimensions=3)
        flat_expected = expected * ratio
    else:
        flat_expected = expected
    billboard = ortep_atom_billboard_traces(_scene(atom), style)[0]
    assert np.linalg.norm(np.column_stack([billboard.x, billboard.y, billboard.z]), axis=1).max() == pytest.approx(flat_expected)
    figure = render_ortep_flat(_scene(atom), style)
    try:
        assert figure.axes[0].patches[0].width / 2 == pytest.approx(flat_expected)
    finally:
        plt.close(figure)
    silhouette = {**style, "ortep_outline_contour": "ellipsoid_silhouette"}
    silhouette_trace = ortep_atom_billboard_traces(_scene(atom), silhouette)[0]
    assert np.linalg.norm(
        np.column_stack([silhouette_trace.x, silhouette_trace.y, silhouette_trace.z]), axis=1
    ).max() == pytest.approx(expected)
    assert atom["uiso"] == 0.2


def test_crystallographic_mode_preserves_anisotropy_and_small_hydrogens():
    from mat_viewer.ortep import render_ortep_flat
    import matplotlib.pyplot as plt

    style = {"ortep_adp_mode": "crystallographic", "min_atom_radius": 0.5}
    matrix = np.diag([0.004, 0.001, 0.002])
    atom = _atom("H", matrix.copy())
    lengths, _ = _render(atom, **style)
    np.testing.assert_allclose(lengths, _expected_lengths(matrix))
    from mat_viewer.ortep.core import _probability_scale

    ratio = _probability_scale(0.5, dimensions=2) / _probability_scale(0.5, dimensions=3)
    figure = render_ortep_flat(_scene(atom), style)
    try:
        ellipse = figure.axes[0].patches[0]
        np.testing.assert_allclose(
            [ellipse.width / 2, ellipse.height / 2], lengths[[0, 2]] * ratio
        )
    finally:
        plt.close(figure)
    silhouette = render_ortep_flat(
        _scene(atom), {**style, "ortep_outline_contour": "ellipsoid_silhouette"}
    )
    try:
        ellipse = silhouette.axes[0].patches[0]
        np.testing.assert_allclose([ellipse.width / 2, ellipse.height / 2], lengths[[0, 2]])
    finally:
        plt.close(silhouette)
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
    ("unknown", None),
    ("fixed_hydrogen_radius", np.nan),
    ("visual_clamped", "wide"),
    (None, 0),
    (None, -0.2),
])
def test_invalid_display_policies_are_rejected(mode, radius):
    from mat_viewer.render.contracts import RenderSpec

    with pytest.raises(ValueError, match="ORTEP displacement size|positive number of angstroms"):
        RenderSpec(ortep_adp_mode=mode, ortep_hydrogen_radius=radius)


def test_fixed_mode_without_a_radius_uses_the_same_display_default():
    from mat_viewer.render.contracts import RenderSpec
    from mat_viewer.render.ortep_policy import FLAT_DISPLAY_HYDROGEN_RADIUS_A, OrtepPolicy

    RenderSpec(representation="ortep", ortep_adp_mode="fixed_hydrogen_radius")
    policy = OrtepPolicy("fixed_hydrogen_radius", 0.5, None, 0.0)
    assert policy.hydrogen_radius == FLAT_DISPLAY_HYDROGEN_RADIUS_A


def test_non_fixed_mode_drops_an_inherited_radius():
    from mat_viewer.render.ortep_policy import OrtepPolicy, _IGNORED_RADIUS_WARNINGS

    _IGNORED_RADIUS_WARNINGS.clear()
    with pytest.warns(UserWarning, match="ignored"):
        policy = OrtepPolicy("crystallographic", 0.5, 0.3, 0.0)
    assert policy.mode == "crystallographic"
    assert policy.hydrogen_radius is None
    lengths, _drawn = _render(
        _atom("C", np.diag([0.05, 0.04, 0.03])),
        ortep_adp_mode="crystallographic",
        ortep_hydrogen_radius=0.3,
    )
    np.testing.assert_allclose(lengths, _expected_lengths(np.diag([0.05, 0.04, 0.03])))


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
    assert result.ortep_adp["mode"] == "crystallographic"
    assert result.ortep_adp["probability"] == 0.5
    assert result.ortep_adp["visual_cap"] is False
    payload = path.read_bytes()
    assert b"/Subject" in payload
    assert b'"mode": "crystallographic"' in payload
    import re
    import zlib

    drawing = b""
    for stream in re.findall(rb"stream\r?\n(.*?)\r?\nendstream", payload, re.S):
        try:
            drawing += zlib.decompress(stream)
        except zlib.error:
            drawing += stream
    assert b" m\n" in drawing and b" l\n" in drawing
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    canvas = FigureCanvasAgg(result._mpl)
    canvas.draw()
    rgba = np.asarray(canvas.buffer_rgba())
    assert int((rgba[:, :, :3].min(axis=2) < 250).sum()) > 20


def test_default_flat_ortep_keeps_the_historical_hydrogen_radius():
    """Neither mode nor radius: flat H/D stays a 0.15 Å display circle.

    That radius is the shared fixed-H display default, not a measured ADP. The
    style no longer carries an injected radius; the policy resolves it. A site
    with no ADP still draws. An explicit visual cap is a different choice and
    is not this default.
    """
    import matplotlib.pyplot as plt
    from mat_viewer.render.api import render
    from mat_viewer.render.ortep_policy import FLAT_DISPLAY_HYDROGEN_RADIUS_A, OrtepPolicy
    from mat_viewer.render.style.core import validate_style_schema

    riding = _atom("H", 0.08)
    missing = {"elem": "H", "label": "H2", "cart": [1.2, 0.0, 0.0], "color": "#CCCCCC"}
    carbon = _atom("C", np.diag([0.05, 0.04, 0.03]))
    style = validate_style_schema({"material": "flat", "style": "ortep"})
    assert not style.get("ortep_hydrogen_radius")
    assert style.get("ortep_adp_mode") is None
    policy = OrtepPolicy.from_style(style)
    assert policy.mode == "fixed_hydrogen_radius"
    assert policy.hydrogen_radius == FLAT_DISPLAY_HYDROGEN_RADIUS_A
    result = render(_scene(riding, missing, carbon), {"material": "flat", "style": "ortep"})
    figure = result._mpl
    try:
        radii = np.array([patch.width / 2 for patch in figure.axes[0].patches])
    finally:
        plt.close(figure)
    assert int(np.isclose(radii, FLAT_DISPLAY_HYDROGEN_RADIUS_A).sum()) >= 2
    from mat_viewer.ortep.core import _probability_scale

    ratio = _probability_scale(0.5, dimensions=2) / _probability_scale(0.5, dimensions=3)
    carbon_3d = float(_expected_lengths(np.diag([0.05, 0.04, 0.03]))[0])
    assert float(radii.max()) == pytest.approx(carbon_3d * ratio)
    assert float(radii.max()) < carbon_3d
    explicit = validate_style_schema(
        {"material": "flat", "style": "ortep", "ortep_adp_mode": "visual_clamped"}
    )
    assert not explicit.get("ortep_hydrogen_radius")
    assert OrtepPolicy.from_style(explicit).mode == "visual_clamped"


def test_probability_contours_have_a_stable_ratio():
    from mat_viewer.ortep.core import CHI2_2D_50, CHI2_3D_50, _probability_scale

    k2 = _probability_scale(0.5, dimensions=2)
    k3 = _probability_scale(0.5, dimensions=3)
    assert k2 == pytest.approx(np.sqrt(CHI2_2D_50))
    assert k3 == pytest.approx(np.sqrt(CHI2_3D_50))
    # Scientific probability definitions. About 1.306 at p=0.5 and 1.413 at p=0.3.
    assert k3 / k2 == pytest.approx(1.306403228306846)
    low = _probability_scale(0.3, dimensions=3) / _probability_scale(0.3, dimensions=2)
    assert low == pytest.approx(1.4127023242759154)
    assert low > k3 / k2


def test_unset_mode_shares_the_fixed_hydrogen_cache_identity():
    from mat_viewer.render.ortep_policy import effective_adp_cache_fields

    assert effective_adp_cache_fields(None, None) == effective_adp_cache_fields(
        "fixed_hydrogen_radius", None
    ) == ("fixed_hydrogen_radius", 0.15)
    assert effective_adp_cache_fields(None, None) != effective_adp_cache_fields(
        "visual_clamped", None
    )
    assert effective_adp_cache_fields(None, 0.15)[0] == "fixed_hydrogen_radius"


def test_plotly_policy_text_does_not_change_png_pixels():
    from io import BytesIO

    from PIL import Image

    from mat_viewer.render.export import tag_plotly_png

    image = Image.fromarray(
        np.linspace(0, 255, 80 * 60, dtype=np.uint8).reshape(60, 80), mode="L"
    ).convert("RGBA")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    original = buffer.getvalue()
    tagged = tag_plotly_png(original, {"mode": "visual_clamped", "probability": 0.5})
    with Image.open(BytesIO(original)) as before, Image.open(BytesIO(tagged)) as after:
        assert np.array_equal(np.asarray(before), np.asarray(after))
        assert "visual_clamped" in after.info["Description"]


def test_default_hydrogen_spheres_omit_principal_lines_without_a_warning():
    scene = _scene(_atom("H", .07), _atom("D", .06), _atom("C", .04))
    spec = {"representation": "ortep", "ortep_mode": "hatch", "show_cell": False, "show_hydrogen": True}
    default = prepare_render(scene, render=spec)
    assert not default.warnings
    assert sum(p.semantic_id.endswith(":hatch") for p in default.primitives) == 1
    assert sum(p.semantic_id.endswith(":axes") for p in default.primitives) == 1
    fixed = prepare_render(scene, render={**spec, "ortep_hydrogen_radius": .17})
    assert sum(p.semantic_id.endswith(":hatch") for p in fixed.primitives) == 1
    assert sum(p.semantic_id.endswith(":axes") for p in fixed.primitives) == 1
    clamped = prepare_render(scene, render={**spec, "ortep_adp_mode": "visual_clamped"})
    assert sum(p.semantic_id.endswith(":hatch") for p in clamped.primitives) == 3
    assert sum(p.semantic_id.endswith(":axes") for p in clamped.primitives) == 3
    for mode in ("visual_clamped", "crystallographic", "fixed_hydrogen_radius"):
        chosen = prepare_render(scene, render={**spec, "ortep_adp_mode": mode})
        assert not chosen.warnings, mode
