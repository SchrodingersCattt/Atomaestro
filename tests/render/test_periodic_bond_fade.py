"""Display-only outward periodic extensions with an along-bond opacity gradient."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from mat_viewer.loader import build_bundle_scene
from mat_viewer.loader.structure_input import load_structure_input
from mat_viewer.presets import DEFAULT_STYLE
from mat_viewer.render.contracts import CameraSpec
from mat_viewer.render.periodic_fade import (
    PERIODIC_FADE_RAMP,
    gradient_pieces,
    outward_periodic_stubs,
    plotly_periodic_fade_traces,
)
from mat_viewer.render.planning import prepare_render

EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "periodic_bond_fade"
MOF = EXAMPLES / "mof_pcu_framework.cif"
CHAIN = EXAMPLES / "perovskite_1d_chain.cif"


def _scene(path: Path, mode: str = "unit_cell"):
    loaded = load_structure_input(path)
    return build_bundle_scene(
        loaded.frames[0].bundle,
        display_mode=mode,
        include_boundary_replicas=True,
    )


def _fractional(scene, points):
    inverse = np.linalg.inv(np.asarray(scene["M"], dtype=float))
    return np.asarray(points, dtype=float) @ inverse


def _plan(scene, fade: bool, outer: float = 0.0, representation: str = "ball_stick"):
    center = np.mean([atom["cart"] for atom in scene["draw_atoms"]], axis=0)
    camera = CameraSpec(
        position=(18.0, 14.0, 12.0),
        target=tuple(float(v) for v in center),
        up=(0.0, 0.0, 1.0),
        projection="orthographic",
        ortho_scale=16.0,
        near=0.1,
        far=200.0,
    )
    return prepare_render(
        scene,
        camera=camera,
        render={
            "width": 360,
            "height": 280,
            "representation": representation,
            "show_cell": True,
            "show_axes": False,
            "fade_periodic_bonds": fade,
            "periodic_bond_opacity": outer,
        },
    )


def _core_primitives(plan):
    return [
        primitive
        for viewport in plan.viewports
        for primitive in viewport.primitives
        if not str(primitive.semantic_id).startswith("periodic_fade:")
    ]


def _stub_primitives(plan):
    return [
        primitive
        for viewport in plan.viewports
        for primitive in viewport.primitives
        if str(primitive.semantic_id).startswith("periodic_fade:")
    ]


def test_default_style_keeps_periodic_fade_off():
    assert DEFAULT_STYLE["fade_periodic_bonds"] is False
    assert DEFAULT_STYLE["periodic_bond_opacity"] == pytest.approx(0.0)


def test_chain_unit_cell_has_two_outward_stubs_one_per_end():
    scene = _scene(CHAIN)
    assert scene["connectivity_rank"] == 1
    stubs = outward_periodic_stubs(scene)
    assert len(stubs) == 2
    ends = sorted(float(_fractional(scene, stub.end)[2]) for stub in stubs)
    assert ends[0] == pytest.approx(-0.5, abs=1e-3)
    assert ends[1] == pytest.approx(1.5, abs=1e-3)
    starts = sorted(float(_fractional(scene, stub.start)[2]) for stub in stubs)
    assert starts[0] == pytest.approx(0.0, abs=1e-3)
    assert starts[1] == pytest.approx(1.0, abs=1e-3)


def test_mof_unit_cell_has_outward_stubs_on_every_face():
    scene = _scene(MOF)
    assert scene["connectivity_rank"] == 3
    stubs = outward_periodic_stubs(scene)
    # Eight corner nodes, three outward axis directions each.
    assert len(stubs) == 24
    directions = set()
    for stub in stubs:
        delta = _fractional(scene, stub.end) - _fractional(scene, stub.start)
        axis = int(np.argmax(np.abs(delta)))
        directions.add((axis, int(np.sign(delta[axis]))))
        assert np.any(_fractional(scene, stub.end) < -1e-4) or np.any(
            _fractional(scene, stub.end) > 1.0 + 1e-4
        )
    assert directions == {(0, -1), (0, 1), (1, -1), (1, 1), (2, -1), (2, 1)}


def test_gradient_pieces_fade_from_core_toward_outside():
    scene = _scene(CHAIN)
    stub = outward_periodic_stubs(scene)[0]
    pieces = gradient_pieces(stub, 0.0, steps=4)
    opacities = [piece[3] for piece in pieces]
    assert opacities == sorted(opacities, reverse=True)
    assert opacities[0] > 0.9
    assert opacities[-1] < 0.1
    pieces = gradient_pieces(stub, 0.4, steps=4)
    assert pieces[-1][3] > 0.4
    assert pieces[-1][3] < 0.5


@pytest.mark.parametrize("path", [CHAIN, MOF])
def test_fade_adds_stub_primitives_and_leaves_core_unchanged(path):
    scene = _scene(path)
    off = _plan(scene, False)
    on = _plan(scene, True)
    assert _stub_primitives(off) == []
    stubs = _stub_primitives(on)
    assert stubs
    core_off = _core_primitives(off)
    core_on = _core_primitives(on)
    assert [p.semantic_id for p in core_off] == [p.semantic_id for p in core_on]
    assert [tuple(p.rgba) for p in core_off] == [tuple(p.rgba) for p in core_on]
    for primitive in stubs:
        ramp = primitive.metadata[PERIODIC_FADE_RAMP]
        # Opaque at the core-side end of the primitive's ramp segment and
        # lower toward the outside.
        assert ramp[0] >= ramp[1]


def test_stub_ramp_reaches_outer_opacity():
    scene = _scene(CHAIN)
    on = _plan(scene, True, outer=0.0)
    ramps = [p.metadata[PERIODIC_FADE_RAMP] for p in _stub_primitives(on)]
    assert max(r[0] for r in ramps) == pytest.approx(1.0)
    assert min(r[1] for r in ramps) == pytest.approx(0.0)
    on = _plan(scene, True, outer=0.3)
    ramps = [p.metadata[PERIODIC_FADE_RAMP] for p in _stub_primitives(on)]
    assert min(r[1] for r in ramps) == pytest.approx(0.3)


def test_cpu_raster_shows_gradient_only_outside_core():
    from mat_viewer.render.cpu.raster import render_rgba

    scene = _scene(CHAIN)
    off = np.asarray(render_rgba(_plan(scene, False)), dtype=int)
    on = np.asarray(render_rgba(_plan(scene, True)), dtype=int)
    changed = np.abs(off - on).sum(axis=-1) > 10
    assert changed.any()
    white_off = np.all(off[..., :3] > 245, axis=-1)
    # Almost all changed pixels are newly drawn outward stubs.
    assert (changed & white_off).sum() > 5 * (changed & ~white_off).sum()


def test_plotly_traces_carry_stepped_gradient():
    scene = _scene(MOF)
    assert plotly_periodic_fade_traces(scene, {"fade_periodic_bonds": False}) == []
    traces = plotly_periodic_fade_traces(scene, {"fade_periodic_bonds": True})
    opacities = sorted({round(float(trace["opacity"]), 2) for trace in traces})
    assert len(opacities) > 5
    assert opacities[0] < 0.1
    assert opacities[-1] > 0.9


def _camera_for(scene):
    center = np.mean([atom["cart"] for atom in scene["draw_atoms"]], axis=0)
    return CameraSpec(
        position=(18.0, 14.0, 12.0),
        target=tuple(float(v) for v in center),
        up=(0.0, 0.0, 1.0),
        projection="orthographic",
        ortho_scale=16.0,
        near=0.1,
        far=200.0,
    )


def test_hidden_starts_emit_no_stubs():
    """Invisible / H-off starts must not grow floating stubs (ACK 1)."""
    scene = _scene(CHAIN)
    # Mark the Pb ends hidden; stubs currently start on those sites.
    for atom in scene["draw_atoms"]:
        if atom.get("elem") == "Pb":
            atom["_render_visible"] = False
    assert outward_periodic_stubs(scene) == []

    # Same gate via the RenderPlan visibility set (show_hydrogen off on a
    # hydrogen-bearing start would also empty the set; here atom_reps omits
    # the hidden Pbs after prepare_render filters _render_visible).
    hidden = _scene(CHAIN)
    for atom in hidden["draw_atoms"]:
        if atom.get("elem") == "Pb":
            atom["_render_visible"] = False
    plan = prepare_render(
        hidden,
        camera=_camera_for(hidden),
        render={
            "width": 200,
            "height": 160,
            "fade_periodic_bonds": True,
            "periodic_bond_opacity": 0.0,
        },
    )
    assert _stub_primitives(plan) == []


def test_translated_1d_chain_only_outward_ends():
    """Atoms off the cell face still only emit outward continuations."""
    scene = _scene(CHAIN)
    lattice = np.asarray(scene["M"], dtype=float)
    shift = 0.25 * lattice[2]
    for atom in scene["draw_atoms"]:
        atom["cart"] = list(np.asarray(atom["cart"], dtype=float) + shift)
    for bond in scene["bonds"]:
        bond["start"] = list(np.asarray(bond["start"], dtype=float) + shift)
        bond["end"] = list(np.asarray(bond["end"], dtype=float) + shift)
    stubs = outward_periodic_stubs(scene)
    assert stubs
    inverse = np.linalg.inv(lattice)
    for stub in stubs:
        start_f = np.asarray(stub.start, dtype=float) @ inverse
        end_f = np.asarray(stub.end, dtype=float) @ inverse
        assert np.all(start_f >= -1e-4) and np.all(start_f <= 1.0 + 1e-4)
        assert np.any(end_f < -1e-4) or np.any(end_f > 1.0 + 1e-4)
        # Displacement leaves the cell; never points back inside from a
        # start that is already outside.
        assert not (np.all(end_f >= -1e-4) and np.all(end_f <= 1.0 + 1e-4))


def test_partial_pbc_skips_nonperiodic_axes():
    scene = _scene(MOF)
    scene = dict(scene)
    scene["pbc"] = (True, True, False)
    stubs = outward_periodic_stubs(scene)
    assert stubs  # still stubs on a/b
    inverse = np.linalg.inv(np.asarray(scene["M"], dtype=float))
    for stub in stubs:
        delta = (np.asarray(stub.end) - np.asarray(stub.start)) @ inverse
        # No meaningful continuation along the non-periodic c axis alone.
        assert abs(float(delta[2])) <= 1e-3 or abs(float(delta[0])) > 1e-3 or abs(
            float(delta[1])
        ) > 1e-3
        end_f = np.asarray(stub.end, dtype=float) @ inverse
        # Outside criterion ignores the non-periodic axis.
        assert end_f[0] < -1e-4 or end_f[0] > 1.0 + 1e-4 or end_f[1] < -1e-4 or end_f[
            1
        ] > 1.0 + 1e-4


def test_rank0_molecule_emits_no_periodic_stubs():
    scene = _scene(CHAIN)
    scene = dict(scene)
    scene["connectivity_rank"] = 0
    assert outward_periodic_stubs(scene) == []
    scene["connectivity_rank"] = 1
    scene["display_mode"] = "cluster"
    assert outward_periodic_stubs(scene) == []
    scene["display_mode"] = "asymmetric_unit"
    assert outward_periodic_stubs(scene) == []


def test_boundary_replicas_do_not_emit_inward_stubs():
    scene = _scene(CHAIN)
    # Synthesize a replica start strictly outside the cell with a vector that
    # points back into the cell — must not become a stub.
    lattice = np.asarray(scene["M"], dtype=float)
    outside = scene["draw_atoms"][0].copy()
    outside["cart"] = list(np.asarray(outside["cart"], dtype=float) + 1.4 * lattice[2])
    outside["_image_shift"] = (0, 0, 2)
    outside["_source_index"] = 0
    scene = dict(scene)
    scene["draw_atoms"] = list(scene["draw_atoms"]) + [outside]
    stubs = outward_periodic_stubs(scene)
    inverse = np.linalg.inv(lattice)
    for stub in stubs:
        start_f = np.asarray(stub.start, dtype=float) @ inverse
        # Starts must stay inside/on the reference cell along periodic axes.
        assert float(start_f[2]) >= -1e-4
        assert float(start_f[2]) <= 1.0 + 1e-4


def test_hetero_stub_alpha_monotonic_no_mid_bump():
    """One continuous / shared-source stub: alpha decreases along the axis."""
    scene = _scene(CHAIN)
    plan = _plan(scene, True, outer=0.0)
    stubs = _stub_primitives(plan)
    assert stubs
    by_source: dict[str, list] = {}
    for primitive in stubs:
        key = ":".join(str(primitive.semantic_id).split(":")[:2])
        by_source.setdefault(key, []).append(primitive)
    for group in by_source.values():
        if len(group) == 1 and PERIODIC_FADE_RAMP in group[0].metadata:
            start_a, end_a = group[0].metadata[PERIODIC_FADE_RAMP]
            samples = [start_a + (end_a - start_a) * t for t in (0.0, 0.25, 0.5, 0.75, 1.0)]
            assert samples == sorted(samples, reverse=True)
            # Midpoint must not exceed either endpoint (no compositing bump).
            assert samples[2] <= samples[0] + 1e-9
            assert samples[2] >= samples[-1] - 1e-9
        else:
            ordered = sorted(
                group,
                key=lambda p: int(str(p.semantic_id).rsplit(":", 1)[-1])
                if str(p.semantic_id).rsplit(":", 1)[-1].isdigit()
                else 0,
            )
            opacities = [float(p.rgba[3]) for p in ordered]
            assert opacities == sorted(opacities, reverse=True)


def test_cpu_flat_vs_smooth_never_opaque_without_warning():
    scene = _scene(CHAIN)
    smooth = prepare_render(
        scene,
        camera=_camera_for(scene),
        render={
            "width": 200,
            "height": 160,
            "shading": "smooth",
            "backend": "cpu",
            "fade_periodic_bonds": True,
            "periodic_bond_opacity": 0.0,
        },
    )
    flat = prepare_render(
        scene,
        camera=_camera_for(scene),
        render={
            "width": 200,
            "height": 160,
            "shading": "flat",
            "backend": "cpu",
            "fade_periodic_bonds": True,
            "periodic_bond_opacity": 0.0,
        },
    )

    def _policy_ok(plan):
        stubs = _stub_primitives(plan)
        warnings = " ".join(plan.warnings or [])
        if not stubs:
            assert "periodic bond fade" in warnings
            return
        # Fade present: either ramp metadata or stepped opacities < 1.
        has_ramp = any(
            PERIODIC_FADE_RAMP in (p.metadata or {}) for p in stubs
        )
        opacities = sorted({round(float(p.rgba[3]), 3) for p in stubs})
        stepped = len(opacities) > 1 or (opacities and opacities[0] < 0.999)
        if has_ramp:
            for primitive in stubs:
                ramp = (primitive.metadata or {}).get(PERIODIC_FADE_RAMP)
                if ramp is not None:
                    assert ramp[0] >= ramp[1]
            return
        assert stepped, "opaque stubs without fade or warning"

    _policy_ok(smooth)
    _policy_ok(flat)


def test_renderplan_plotly_follows_fade_or_omit_policy():
    scene = _scene(MOF)
    plan = prepare_render(
        scene,
        camera=_camera_for(scene),
        render={
            "width": 200,
            "height": 160,
            "backend": "plotly",
            "fade_periodic_bonds": True,
            "periodic_bond_opacity": 0.0,
        },
    )
    stubs = _stub_primitives(plan)
    warnings = " ".join(plan.warnings or [])
    if not stubs:
        assert "periodic bond fade" in warnings
        return
    opacities = sorted({round(float(p.rgba[3]), 3) for p in stubs})
    # Stepped path for Plotly RenderPlan: tip near 0, core near 1.
    assert opacities[0] < 0.15
    assert opacities[-1] > 0.85
    # No primitive carries a ramp that Plotly would silently ignore.
    for primitive in stubs:
        assert PERIODIC_FADE_RAMP not in (primitive.metadata or {})


def test_plotly_legacy_respects_hidden_starts():
    scene = _scene(CHAIN)
    for atom in scene["draw_atoms"]:
        if atom.get("elem") == "Pb":
            atom["_render_visible"] = False
    assert (
        plotly_periodic_fade_traces(scene, {"fade_periodic_bonds": True}) == []
    )


def test_gpu_backend_omits_stubs_with_warning():
    scene = _scene(CHAIN)
    plan = prepare_render(
        scene,
        camera=_camera_for(scene),
        render={
            "width": 200,
            "height": 160,
            "backend": "gpu",
            "fade_periodic_bonds": True,
            "periodic_bond_opacity": 0.0,
        },
    )
    assert _stub_primitives(plan) == []
    assert any("periodic bond fade" in w for w in (plan.warnings or []))
