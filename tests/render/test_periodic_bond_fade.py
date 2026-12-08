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
