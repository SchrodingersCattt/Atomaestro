"""Unset ORTEP size mode draws H/D as fixed-radius plain spheres on every path.

Most H/D sites in X-ray structures ride on their parent atom, so their
displacement parameters are not measured. With no size mode chosen, every
ORTEP path draws H/D at the fixed display radius without principal axes,
sections, octant shading, or hatching. Other atoms keep the visual eigenvalue
ceiling. An explicit mode keeps its meaning, and a notice is raised only when
the input declares anisotropic H/D tensors that the default does not draw.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from mat_viewer.render.geometry import ellipsoid_principal_axes
from mat_viewer.render.ortep_policy import (
    FLAT_DISPLAY_HYDROGEN_RADIUS_A,
    MAX_ORTEP_UISO_BY_ELEMENT,
    MEASURED_HYDROGEN_ADP_NOTICE,
    OrtepPolicy,
    adp_mode_is_default,
    resolve_adp_mode,
)
from mat_viewer.render.planning import prepare_render

HEAVY_U = np.diag([0.05, 0.03, 0.02])
ANISO_H_U = np.diag([0.040, 0.020, 0.012])
EXPLICIT_MODES = ("visual_clamped", "crystallographic", "fixed_hydrogen_radius")


def _atom(element, *, uiso=None, matrix=None, x=0.0):
    atom = {"elem": element, "label": f"{element}{x:g}", "cart": [x, 0.0, 0.0], "color": "#888888"}
    if matrix is not None:
        atom["U"] = np.asarray(matrix, dtype=float)
        atom["uiso"] = float(np.trace(matrix) / 3.0)
    if uiso is not None:
        atom["uiso"] = float(uiso)
    return atom


def _riding_scene():
    return {
        "draw_atoms": [
            _atom("H", uiso=0.06, x=0.0),
            _atom("D", uiso=0.05, x=1.5),
            _atom("C", matrix=HEAVY_U, x=3.0),
        ],
        "bonds": [],
    }


def _measured_scene():
    return {
        "draw_atoms": [
            _atom("H", matrix=ANISO_H_U, x=0.0),
            _atom("H", matrix=ANISO_H_U, x=1.5),
            _atom("C", matrix=HEAVY_U, x=3.0),
        ],
        "bonds": [],
    }


def _plan(scene, **render):
    return prepare_render(
        scene,
        render={
            "representation": "ortep",
            "ortep_mode": "hatch",
            "show_cell": False,
            "show_hydrogen": True,
            **render,
        },
    )


def _decorated(plan, suffix):
    return sorted(
        p.semantic_id.split(":")[2]
        for p in plan.primitives
        if str(p.semantic_id).startswith("atom:") and p.semantic_id.endswith(suffix)
    )


def _lengths(plan):
    out = {}
    for p in plan.primitives:
        sid = str(p.semantic_id)
        if sid.startswith("atom:") and sid.count(":") == 2:
            out[sid.split(":")[2]] = np.asarray(p.metadata["_raster_lengths"], dtype=float)
    return out


def test_unset_mode_resolves_to_the_fixed_hydrogen_radius_once():
    assert resolve_adp_mode(None, None) == "fixed_hydrogen_radius"
    assert adp_mode_is_default(None, None)
    assert not adp_mode_is_default(None, 0.2)
    for mode in EXPLICIT_MODES:
        assert resolve_adp_mode(mode, None) == mode
        assert not adp_mode_is_default(mode, None)
    policy = OrtepPolicy(None, 0.5, None, 0.0)
    assert policy.mode == "fixed_hydrogen_radius"
    assert policy.hydrogen_radius == FLAT_DISPLAY_HYDROGEN_RADIUS_A
    assert policy.plain_sphere("H") and policy.plain_sphere("d")
    assert not policy.plain_sphere("C")


def test_plan_default_draws_plain_hydrogen_spheres_without_warning():
    plan = _plan(_riding_scene())
    assert not plan.warnings
    assert _decorated(plan, ":axes") == ["C3"]
    assert _decorated(plan, ":hatch") == ["C3"]
    lengths = _lengths(plan)
    np.testing.assert_allclose(lengths["H0"], FLAT_DISPLAY_HYDROGEN_RADIUS_A)
    np.testing.assert_allclose(lengths["D1.5"], FLAT_DISPLAY_HYDROGEN_RADIUS_A)
    assert plan.metadata["ortep_adp"]["mode"] == "fixed_hydrogen_radius"


def test_explicit_visual_clamped_keeps_hydrogen_symbols():
    plan = _plan(_riding_scene(), ortep_adp_mode="visual_clamped")
    assert not plan.warnings
    assert _decorated(plan, ":axes") == ["C3", "D1.5", "H0"]
    assert _decorated(plan, ":hatch") == ["C3", "D1.5", "H0"]
    expected = ellipsoid_principal_axes(np.eye(3) * MAX_ORTEP_UISO_BY_ELEMENT["H"], probability=0.5)[0]
    np.testing.assert_allclose(_lengths(plan)["H0"], expected)


def test_explicit_crystallographic_draws_measured_hydrogen_tensors():
    plan = _plan(_measured_scene(), ortep_adp_mode="crystallographic")
    assert not plan.warnings
    expected = ellipsoid_principal_axes(ANISO_H_U, probability=0.5)[0]
    np.testing.assert_allclose(_lengths(plan)["H0"], expected)
    assert "H0" in _decorated(plan, ":axes")


def test_measured_hydrogen_tensors_raise_one_notice_by_default():
    plan = _plan(_measured_scene())
    assert list(plan.warnings).count(MEASURED_HYDROGEN_ADP_NOTICE) == 1
    assert len(plan.warnings) == 1
    assert "--ortep-adp-mode crystallographic" in MEASURED_HYDROGEN_ADP_NOTICE
    assert "ortep_adp_mode='crystallographic'" in MEASURED_HYDROGEN_ADP_NOTICE
    np.testing.assert_allclose(_lengths(plan)["H0"], FLAT_DISPLAY_HYDROGEN_RADIUS_A)
    for mode in EXPLICIT_MODES:
        assert not _plan(_measured_scene(), ortep_adp_mode=mode).warnings, mode
    assert not _plan(_measured_scene(), ortep_hydrogen_radius=0.2).warnings
    # Hidden hydrogens are not reported.
    assert not _plan(_measured_scene(), show_hydrogen=False).warnings


@pytest.mark.parametrize("mode", (None, *EXPLICIT_MODES))
def test_heavy_atoms_do_not_depend_on_the_hydrogen_default(mode):
    baseline = _lengths(_plan(_riding_scene(), ortep_adp_mode="visual_clamped"))["C3"]
    np.testing.assert_allclose(_lengths(_plan(_riding_scene(), ortep_adp_mode=mode))["C3"], baseline)


def test_plotly_adapter_follows_the_plan():
    from mat_viewer.render.plotly import build_figure

    def names(plan):
        return sorted(
            str(trace.meta["mv_id"]) for trace in build_figure(plan).data
            if (trace.meta or {}).get("mv_id", "").endswith((":axes", ":hatch"))
        )

    default = names(_plan(_riding_scene()))
    clamped = names(_plan(_riding_scene(), ortep_adp_mode="visual_clamped"))
    assert default and all(":C3:" in name for name in default)
    assert any(":H0:" in name for name in clamped)


def _legacy_style(mode):
    return {
        "ortep_adp_mode": mode,
        "ortep_octant_hatching": True,
        "ortep_octant_shading": True,
        "ortep_show_principal_axes": True,
    }


def _points(traces):
    out = []
    for trace in traces:
        for x in trace.x:
            if x is not None:
                out.append(float(x))
    return np.asarray(out)


@pytest.mark.parametrize(
    "builder",
    ("ortep_axis_dash_traces", "ortep_octant_hatch_traces", "ortep_octant_shade_traces"),
)
def test_legacy_plotly_marks_skip_default_hydrogen(builder):
    from mat_viewer.ortep import core

    build = getattr(core, builder)
    scene = _riding_scene()
    default = _points(build(scene, _legacy_style(None)))
    clamped = _points(build(scene, _legacy_style("visual_clamped")))
    # Hydrogen sits at x=0 and deuterium at x=1.5; carbon at x=3.
    assert default.size and np.all(default > 2.0)
    assert np.any(clamped < 1.0) and np.any((clamped > 1.0) & (clamped < 2.0))


def test_legacy_plotly_mesh_uses_the_fixed_radius_by_default():
    from mat_viewer.ortep import ortep_atom_mesh_traces

    scene = {"draw_atoms": [_atom("H", uiso=0.2)], "bonds": []}
    mesh = ortep_atom_mesh_traces(scene, {})[0]
    radius = np.linalg.norm(np.column_stack([mesh.x, mesh.y, mesh.z]), axis=1).max()
    assert radius == pytest.approx(FLAT_DISPLAY_HYDROGEN_RADIUS_A)


def test_flat_renderer_and_orbit_payload_share_the_default():
    import matplotlib.pyplot as plt
    from mat_viewer.ortep.flat_render import _orbit_payload, render_ortep_flat

    scene = {"draw_atoms": [_atom("H", uiso=0.2)], "bonds": []}
    for style, expected in (({}, FLAT_DISPLAY_HYDROGEN_RADIUS_A), ({"ortep_hydrogen_radius": 0.3}, 0.3)):
        figure = render_ortep_flat(scene, style)
        try:
            assert figure.axes[0].patches[0].width / 2 == pytest.approx(expected)
        finally:
            plt.close(figure)
        policy = OrtepPolicy.from_style(style)
        payload = _orbit_payload(scene["draw_atoms"], [], style, policy, False)
        assert payload["sites"][0][3] == pytest.approx(expected**2)
    clamped = {"ortep_adp_mode": "visual_clamped"}
    payload = _orbit_payload(scene["draw_atoms"], [], clamped, OrtepPolicy.from_style(clamped), False)
    assert payload["sites"][0][3] != pytest.approx(FLAT_DISPLAY_HYDROGEN_RADIUS_A**2)


@pytest.mark.parametrize(("mode", "fixed"), ((None, True), ("visual_clamped", False)))
def test_webgl_viewport_model_follows_the_policy(mode, fixed):
    from mat_viewer.render import webgl

    atoms = [_atom("H", uiso=0.2)]
    backend = SimpleNamespace(
        get_state=lambda key: {"style": "ortep", "structure": "s", "display_options": []},
        scene_for_state=lambda state: {"draw_atoms": atoms, "bonds": []},
        style_for_state=lambda state, scene=None: {"ortep_adp_mode": mode},
        get_camera=lambda key: {},
    )
    model = webgl.viewport_model(backend, "a")
    axes = np.asarray(model["atoms"][0][6]).reshape(3, 3)
    lengths = np.linalg.norm(axes, axis=1)
    if fixed:
        np.testing.assert_allclose(lengths, FLAT_DISPLAY_HYDROGEN_RADIUS_A)
    else:
        assert not np.allclose(lengths, FLAT_DISPLAY_HYDROGEN_RADIUS_A)


def test_dash_controls_show_the_default_and_keep_explicit_modes():
    from mat_viewer.app.ortep_control_sync import ortep_size_patch
    from mat_viewer.app.scene_controls import displayed_hydrogen_radius

    unset = {"ortep_adp_mode": None, "ortep_hydrogen_radius": None}
    assert displayed_hydrogen_radius(unset) == FLAT_DISPLAY_HYDROGEN_RADIUS_A
    trigger = ["ortep-adp-selector"]
    # Hydrating the sidebar with the resolved default is not an edit.
    assert ortep_size_patch(trigger, unset, "fixed_hydrogen_radius", FLAT_DISPLAY_HYDROGEN_RADIUS_A) == {}
    assert ortep_size_patch(trigger, unset, "visual_clamped", None) == {
        "ortep_adp_mode": "visual_clamped",
        "ortep_hydrogen_radius": None,
    }
    saved = {"ortep_adp_mode": "visual_clamped", "ortep_hydrogen_radius": None}
    assert displayed_hydrogen_radius(saved) is None
    assert ortep_size_patch(trigger, saved, "visual_clamped", None) == {}


def test_cache_identity_separates_the_default_from_visual_clamped():
    from mat_viewer.render.ortep_policy import effective_adp_cache_fields

    assert effective_adp_cache_fields(None, None) != effective_adp_cache_fields("visual_clamped", None)
    assert effective_adp_cache_fields("crystallographic", None) == ("crystallographic", None)
