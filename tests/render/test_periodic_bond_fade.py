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


def test_default_style_leaves_periodic_fade_unset():
    # Unset (None) resolves per scene: on, except off for a strict cell.
    assert DEFAULT_STYLE["fade_periodic_bonds"] is None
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


def test_translated_1d_chain_translates_its_stubs():
    """A rigid Cartesian shift of the drawing moves every stub with it.

    Cuts are decided on ``(site, image)`` nodes, not on where the atoms sit
    relative to the cell, so the same two ends are cut and each stub moves
    by exactly the shift.
    """
    scene = _scene(CHAIN)
    before = {
        (s.start_source_index, s.start_image, s.partner_source_index, s.partner_image): s
        for s in outward_periodic_stubs(scene)
    }
    assert len(before) == 2
    lattice = np.asarray(scene["M"], dtype=float)
    shift = 0.25 * lattice[2]
    for atom in scene["draw_atoms"]:
        atom["cart"] = list(np.asarray(atom["cart"], dtype=float) + shift)
    for bond in scene["bonds"]:
        bond["start"] = list(np.asarray(bond["start"], dtype=float) + shift)
        bond["end"] = list(np.asarray(bond["end"], dtype=float) + shift)
    after = {
        (s.start_source_index, s.start_image, s.partner_source_index, s.partner_image): s
        for s in outward_periodic_stubs(scene)
    }
    assert set(after) == set(before)
    for key, stub in after.items():
        assert np.subtract(stub.start, before[key].start) == pytest.approx(shift)
        assert np.subtract(stub.end, before[key].end) == pytest.approx(shift)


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
    expected = len(outward_periodic_stubs(scene))
    assert expected == 2
    scene["connectivity_rank"] = 0
    assert outward_periodic_stubs(scene) == []
    scene["connectivity_rank"] = 1
    # The per-component gate: rank-0 sites never cut, whatever the scene rank.
    import copy

    finite = copy.deepcopy(scene)
    for source in finite["_canonical_source_atoms"]:
        source["_periodic_component_rank"] = 0
    assert outward_periodic_stubs(finite) == []
    # No display-mode gate: the same drawn set has the same cuts whatever
    # mode label the scene carries.
    for mode in ("cluster", "asymmetric_unit", "formula_unit"):
        scene["display_mode"] = mode
        assert len(outward_periodic_stubs(scene)) == expected, mode


def test_boundary_replicas_do_not_emit_inward_stubs():
    """Every stub points away from the drawn segment of the chain.

    Adding the next bridging-halide image beyond the top Pb moves that cut
    outward (to the new end) instead of adding an inward stub, and a second
    drawing of an already drawn node adds nothing.
    """
    import copy

    scene = _scene(CHAIN)
    lattice = np.asarray(scene["M"], dtype=float)
    inverse = np.linalg.inv(lattice)
    stubs = outward_periodic_stubs(scene)
    top_pb = max(
        (s for s in stubs if s.start_image[2] == 1), key=lambda s: s.start[2]
    )
    bridge_index = next(
        index
        for index, atom in enumerate(scene["draw_atoms"])
        if atom["_source_index"] == top_pb.partner_source_index
        and abs(float(atom["frac"][2]) - 0.5) < 1e-6
    )
    extended = copy.deepcopy(scene)
    image = copy.deepcopy(extended["draw_atoms"][bridge_index])
    image["frac"] = list(np.asarray(image["frac"], dtype=float) + [0.0, 0.0, 1.0])
    image["cart"] = list(np.asarray(image["cart"], dtype=float) + lattice[2])
    extended["draw_atoms"].append(image)
    # A second drawing of an already drawn node (frac unchanged).
    extended["draw_atoms"].append(copy.deepcopy(extended["draw_atoms"][0]))
    stubs = outward_periodic_stubs(extended)
    assert len(stubs) == 2
    z = [
        float(np.asarray(atom["cart"], dtype=float) @ inverse[:, 2])
        for atom in extended["draw_atoms"]
    ]
    low, high = min(z), max(z)
    for stub in stubs:
        end_z = float(np.asarray(stub.end, dtype=float) @ inverse[:, 2])
        assert end_z < low - 1e-4 or end_z > high + 1e-4
    # The top cut now starts on the added bridging image.
    assert {s.start_source_index for s in stubs if s.start_image[2] == 1} == {
        top_pb.partner_source_index
    }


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
        ramped = [p for p in group if PERIODIC_FADE_RAMP in (p.metadata or {})]
        if ramped:
            ramped = sorted(ramped, key=lambda p: str(p.semantic_id))
            samples: list[float] = []
            for primitive in ramped:
                start_a, end_a = primitive.metadata[PERIODIC_FADE_RAMP]
                samples.extend(
                    start_a + (end_a - start_a) * t for t in (0.0, 0.5, 1.0)
                )
            assert samples == sorted(samples, reverse=True)
            # The join of two coloured halves must not exceed either end.
            assert samples[len(samples) // 2] <= samples[0] + 1e-9
            assert samples[len(samples) // 2] >= samples[-1] - 1e-9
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


# ── Re-redteam ACK: Plotly show_minor_only, topological suppression, ──
# ── partner colour, bond_groups contract, and coverage gaps. ──────────


def _loaded(path: Path):
    return load_structure_input(path).frames[0].bundle


def _stub_trace_visible(traces):
    return [
        trace.get("visible", True)
        for trace in traces
        if (trace.get("meta") or {}).get("kind") == "periodic_fade_stub"
    ]


@pytest.mark.parametrize("lines", [False, True])
def test_plotly_show_minor_only_hides_major_stubs(lines):
    """Interactive Plotly: major hidden + minor visible → no major stubs.

    Every MOF stub is Zn→O; C is on neither endpoint, so with C minor the
    stubs are major (a stub is minor when either endpoint is minor).
    """
    from mat_viewer.render.style.core import _style_trace_dicts

    scene = _scene(MOF)
    for atom in scene["draw_atoms"]:
        atom["is_minor"] = atom.get("elem") == "C"
    stubs = outward_periodic_stubs(scene)
    assert stubs
    assert all(not scene["draw_atoms"][s.start_atom_index]["is_minor"] for s in stubs)
    traces = plotly_periodic_fade_traces(
        scene, {"fade_periodic_bonds": True}, lines=lines
    )
    assert traces
    for trace in traces:
        assert trace["meta"]["mv_role"] == "bond"
        assert trace["meta"]["mv_minor"] is False
    # A minor atom trace makes the structure count as disordered, so the
    # focus mode is active (otherwise show_minor_only is a no-op).
    minor_marker = {"type": "mesh3d", "meta": {"mv_role": "atom", "mv_minor": True}}
    styled = _style_trace_dicts([minor_marker] + traces, {"show_minor_only": True})
    assert _stub_trace_visible(styled) == [False] * len(traces)
    styled = _style_trace_dicts([minor_marker] + traces, {"show_minor_only": False})
    assert _stub_trace_visible(styled) == [True] * len(traces)


@pytest.mark.parametrize("minor_elem", ["Zn", "O"])
def test_plotly_show_minor_only_keeps_minor_stubs(minor_elem):
    """A minor start (Zn) or a minor partner (O) makes the stub minor."""
    from mat_viewer.render.style.core import _style_trace_dicts

    scene = _scene(MOF)
    for atom in scene["draw_atoms"]:
        atom["is_minor"] = atom.get("elem") == minor_elem
    traces = plotly_periodic_fade_traces(scene, {"fade_periodic_bonds": True})
    assert traces
    assert all(trace["meta"]["mv_minor"] is True for trace in traces)
    styled = _style_trace_dicts(traces, {"show_minor_only": True})
    assert all(_stub_trace_visible(styled))


def test_drawn_suppression_prefers_topology_over_cartesian():
    import copy

    scene = _scene(CHAIN)
    scene = build_bundle_scene(
        _loaded(CHAIN), display_mode="unit_cell", include_boundary_replicas=False
    )
    stubs = outward_periodic_stubs(scene)
    # Strict cell: one cut at each end of the drawn chain segment.
    assert len(stubs) == 2
    stub = stubs[0]
    key = (stub.start_source_index, stub.start_image, stub.partner_source_index, stub.partner_image)

    def keys(items):
        return {
            (s.start_source_index, s.start_image, s.partner_source_index, s.partner_image)
            for s in items
        }

    # Drawn bond whose endpoints are topologically the stub's pair but whose
    # cartesian endpoints are elsewhere → suppressed by topology.
    topo = copy.deepcopy(scene)
    partner = copy.deepcopy(topo["draw_atoms"][2])
    partner["_source_index"] = stub.partner_source_index
    source = topo["_canonical_source_atoms"][stub.partner_source_index]
    origin = np.asarray(
        source.get("_bond_image_origin", source.get("frac")),
        dtype=float,
    )
    partner["frac"] = (origin + np.asarray(stub.partner_image, dtype=float)).tolist()
    partner.pop("_wrapped_frac", None)
    partner["_image_shift"] = (0, 0, 0)
    partner["_render_visible"] = False
    topo["draw_atoms"].append(partner)
    topo["bonds"].append(
        {
            "i": stub.start_atom_index,
            "j": len(topo["draw_atoms"]) - 1,
            "start": [99.0, 99.0, 99.0],
            "end": [98.0, 98.0, 98.0],
        }
    )
    remaining = outward_periodic_stubs(topo)
    assert key not in keys(remaining)
    assert len(remaining) == 1

    # Drawn bond whose cartesian endpoint coincides with the stub end but
    # whose endpoints are a different topological pair → stub survives.
    cart = copy.deepcopy(scene)
    other = next(
        i
        for i, atom in enumerate(cart["draw_atoms"])
        if atom["_source_index"] not in (stub.start_source_index, stub.partner_source_index)
    )
    cart["bonds"].append(
        {
            "i": stub.start_atom_index,
            "j": other,
            "start": list(stub.start),
            "end": list(stub.end),
        }
    )
    assert keys(outward_periodic_stubs(cart)) == keys(stubs)


def test_drawn_suppression_cartesian_fallback_for_unkeyed_bonds():
    import copy

    scene = build_bundle_scene(
        _loaded(CHAIN), display_mode="unit_cell", include_boundary_replicas=False
    )
    stubs = outward_periodic_stubs(scene)
    assert len(stubs) == 2
    stub = stubs[0]
    unkeyed = copy.deepcopy(scene)
    partner = copy.deepcopy(unkeyed["draw_atoms"][2])
    partner.pop("_source_index", None)
    partner["_render_visible"] = False
    unkeyed["draw_atoms"].append(partner)
    unkeyed["bonds"].append(
        {
            "i": stub.start_atom_index,
            "j": len(unkeyed["draw_atoms"]) - 1,
            "start": list(stub.start),
            "end": list(stub.end),
        }
    )
    remaining = outward_periodic_stubs(unkeyed)
    assert remaining == [stubs[1]]


def test_plotly_partner_colour_uses_drawn_replica_render_colour():
    scene = _scene(MOF)
    for atom in scene["draw_atoms"]:
        if atom.get("elem") == "O":
            atom["_render_color"] = "#123456"
    traces = plotly_periodic_fade_traces(scene, {"fade_periodic_bonds": True})
    colors = {str(trace["color"]).lower() for trace in traces}
    assert "#123456" in colors


def test_bond_groups_do_not_restyle_display_only_stubs():
    """Contract: stubs are atom-endpoint styled; bond_groups style drawn bonds."""
    scene = _scene(MOF)
    groups = [
        {
            "id": "all",
            "selector": {"all": True},
            "color": "#00ff00",
            "opacity": 0.3,
            "radius_scale": 3.0,
        }
    ]

    def _split(plan):
        prims = [p for vp in plan.viewports for p in vp.primitives]
        stubs = [p for p in prims if str(p.semantic_id).startswith("periodic_fade:")]
        bonds = [p for p in prims if str(p.semantic_id).startswith("bond:")]
        return stubs, bonds

    plain_stubs, plain_bonds = _split(
        prepare_render(scene, camera=_camera_for(scene), render={"fade_periodic_bonds": True})
    )
    grouped_stubs, grouped_bonds = _split(
        prepare_render(
            scene,
            camera=_camera_for(scene),
            render={"fade_periodic_bonds": True},
            bond_groups=groups,
        )
    )
    assert plain_stubs and len(plain_stubs) == len(grouped_stubs)
    assert [tuple(p.rgba) for p in plain_stubs] == [tuple(p.rgba) for p in grouped_stubs]
    assert [tuple(p.rgba) for p in plain_bonds] != [tuple(p.rgba) for p in grouped_bonds]


@pytest.mark.parametrize(
    "path,expected",
    [
        # A drawn segment of the chain has two ends, one cut each.
        (CHAIN, {"unit_cell": {True: 2, False: 2}, "formula_unit": {True: 2, False: 2}}),
        # Closed cell: 8 corner nodes x 3 outward axes. One motif (strict
        # cell or formula unit): the node's 3 undrawn -a/-b/-c linkers plus
        # the 3 linker ends whose +a/+b/+c node image is not drawn.
        (MOF, {"unit_cell": {True: 24, False: 6}, "formula_unit": {True: 6, False: 6}}),
    ],
)
def test_formula_unit_vs_unit_cell_stub_counts(path, expected):
    for mode, by_replica in expected.items():
        for replicas, count in by_replica.items():
            scene = build_bundle_scene(
                _loaded(path), display_mode=mode, include_boundary_replicas=replicas
            )
            assert len(outward_periodic_stubs(scene)) == count, (mode, replicas)


def test_show_hydrogen_false_drops_stubs_from_hydrogen_starts():
    import copy

    scene = copy.deepcopy(_scene(CHAIN))
    for atom in scene["draw_atoms"]:
        if atom.get("elem") == "Pb":
            atom["elem"] = "H"
            atom["element"] = "H"
    on = prepare_render(
        scene,
        camera=_camera_for(scene),
        render={"fade_periodic_bonds": True, "show_hydrogen": True},
    )
    off = prepare_render(
        scene,
        camera=_camera_for(scene),
        render={"fade_periodic_bonds": True, "show_hydrogen": False},
    )
    assert _stub_primitives(on)
    assert _stub_primitives(off) == []
    assert plotly_periodic_fade_traces(
        scene, {"fade_periodic_bonds": True, "show_hydrogen": False}
    ) == []


@pytest.mark.parametrize("tip", [0.0, 0.2, 1.0])
def test_tip_opacity_ramp_and_stepped(tip):
    scene = _scene(CHAIN)
    smooth = prepare_render(
        scene,
        camera=_camera_for(scene),
        render={"backend": "cpu", "shading": "smooth", "fade_periodic_bonds": True,
                "periodic_bond_opacity": tip},
    )
    primitives = _stub_primitives(smooth)
    assert primitives
    by_stub: dict[str, list] = {}
    for primitive in primitives:
        key = ":".join(str(primitive.semantic_id).split(":")[:2])
        by_stub.setdefault(key, []).append(primitive)
    for group in by_stub.values():
        group = sorted(group, key=lambda p: str(p.semantic_id))
        assert group[0].metadata[PERIODIC_FADE_RAMP][0] == pytest.approx(1.0)
        assert group[-1].metadata[PERIODIC_FADE_RAMP][1] == pytest.approx(tip)
        for earlier, later in zip(group, group[1:]):
            assert earlier.metadata[PERIODIC_FADE_RAMP][1] == pytest.approx(
                later.metadata[PERIODIC_FADE_RAMP][0]
            )
    stepped = prepare_render(
        scene,
        camera=_camera_for(scene),
        render={"backend": "plotly", "fade_periodic_bonds": True,
                "periodic_bond_opacity": tip},
    )
    opacities = [float(p.rgba[3]) for p in _stub_primitives(stepped)]
    assert opacities
    assert min(opacities) >= tip - 1e-9
    if tip == 1.0:
        assert all(o == pytest.approx(1.0) for o in opacities)
    else:
        assert min(opacities) < 1.0


def test_occupancy_zero_disordered_start_emits_no_stub():
    import copy

    scene = copy.deepcopy(_scene(CHAIN))
    for atom in scene["draw_atoms"]:
        if atom.get("elem") == "Pb":
            atom["is_disordered"] = True
            atom["occ"] = 0.0
            atom["occupancy"] = 0.0
    plan = prepare_render(
        scene,
        camera=_camera_for(scene),
        render={"fade_periodic_bonds": True, "disorder": "opacity"},
    )
    assert _stub_primitives(plan) == []


# ── Re-redteam @ 32940c7: RenderPlan→Plotly stub meta, atom_groups ──


def _plotly_trace_dicts(plan):
    from mat_viewer.render.plotly import build_figure

    figure = build_figure(plan)
    return [trace.to_plotly_json() for trace in figure.data]


def _is_stub_trace(trace):
    return "periodic_fade" in str(trace.get("name", ""))


@pytest.mark.parametrize(
    "minor_elem,expect_stub_visible", [("C", False), ("O", True), ("Zn", True)]
)
def test_renderplan_plotly_show_minor_only_stub_visibility(minor_elem, expect_stub_visible):
    from mat_viewer.render.style.core import _style_trace_dicts

    scene = _scene(MOF)
    for atom in scene["draw_atoms"]:
        atom["is_minor"] = atom.get("elem") == minor_elem
    plan = prepare_render(
        scene,
        camera=_camera_for(scene),
        render={"backend": "plotly", "fade_periodic_bonds": True},
    )
    traces = _plotly_trace_dicts(plan)
    stubs = [trace for trace in traces if _is_stub_trace(trace)]
    assert stubs
    for trace in stubs:
        assert trace["meta"]["mv_role"] == "bond"
        assert trace["meta"]["mv_minor"] is expect_stub_visible
        assert str(trace["meta"]["mv_id"]).startswith("mv:periodic_fade:")
    minor_marker = {"type": "mesh3d", "meta": {"mv_role": "atom", "mv_minor": True}}
    styled = _style_trace_dicts(traces + [minor_marker], {"show_minor_only": True})
    visible = [t.get("visible", True) for t in styled if _is_stub_trace(t)]
    assert visible == [expect_stub_visible] * len(stubs)


def _pb_group(**overrides):
    return [{"id": "pb", "selector": {"elements": ["Pb"]}, **overrides}]


def test_atom_group_opacity_zero_removes_stubs():
    scene = _scene(CHAIN)
    plan = prepare_render(
        scene,
        camera=_camera_for(scene),
        render={"fade_periodic_bonds": True},
        atom_groups=_pb_group(opacity=0.0),
    )
    assert _stub_primitives(plan) == []


def test_atom_group_opacity_scales_stub_ramp():
    scene = _scene(CHAIN)
    plan = prepare_render(
        scene,
        camera=_camera_for(scene),
        render={"fade_periodic_bonds": True, "periodic_bond_opacity": 0.2},
        atom_groups=_pb_group(opacity=0.5),
    )
    primitives = _stub_primitives(plan)
    assert primitives
    by_stub: dict[str, list] = {}
    for primitive in primitives:
        key = ":".join(str(primitive.semantic_id).split(":")[:2])
        by_stub.setdefault(key, []).append(primitive)
    for group in by_stub.values():
        group = sorted(group, key=lambda item: str(item.semantic_id))
        assert group[0].metadata[PERIODIC_FADE_RAMP][0] == pytest.approx(0.5)
        assert group[-1].metadata[PERIODIC_FADE_RAMP][1] == pytest.approx(0.1)


def test_atom_group_radius_scale_scales_stub_radius():
    scene = _scene(CHAIN)
    plain = prepare_render(
        scene, camera=_camera_for(scene), render={"fade_periodic_bonds": True}
    )
    scaled = prepare_render(
        scene,
        camera=_camera_for(scene),
        render={"fade_periodic_bonds": True},
        atom_groups=_pb_group(radius_scale=3.0),
    )
    plain_r = [p.metadata["_raster_radius"] for p in _stub_primitives(plain)]
    scaled_r = [p.metadata["_raster_radius"] for p in _stub_primitives(scaled)]
    assert plain_r and len(plain_r) == len(scaled_r)
    for base, big in zip(plain_r, scaled_r):
        assert big == pytest.approx(3.0 * base)


# ── Re-redteam @ 28152de: atom/bond RenderPlan latency meta ──────────


def _trace_group(trace):
    name = str(trace.get("name", ""))
    if "periodic_fade" in name:
        return "stub"
    return name.split(":")[0]


@pytest.mark.parametrize("minor_elem", ["Zn", "O", "C"])
@pytest.mark.parametrize("fade", [True, False])
def test_renderplan_plotly_minor_only_without_injected_marker(minor_elem, fade):
    """End-to-end: real is_minor flags drive atom/bond/stub visibility."""
    from mat_viewer.render.style.core import _style_trace_dicts

    scene = _scene(MOF)
    for atom in scene["draw_atoms"]:
        atom["is_minor"] = atom.get("elem") == minor_elem
    plan = prepare_render(
        scene,
        camera=_camera_for(scene),
        render={"backend": "plotly", "fade_periodic_bonds": fade},
    )
    traces = _plotly_trace_dicts(plan)
    styled = _style_trace_dicts(traces, {"show_minor_only": True})
    seen = {"atom": set(), "bond": set(), "stub": set()}
    for trace in styled:
        group = _trace_group(trace)
        if group not in seen:
            continue
        meta = trace.get("meta") or {}
        assert "mv_minor" in meta, (group, meta)
        seen[group].add((bool(meta["mv_minor"]), trace.get("visible", True)))
    # Minor atoms/bonds/stubs stay visible; major ones are hidden.
    for group in ("atom", "bond"):
        assert seen[group] == {(True, True), (False, False)}, (group, seen[group])
    if fade:
        # Every MOF outward stub is Zn→O; it is minor when either end is.
        assert seen["stub"] == (
            {(True, True)} if minor_elem in {"Zn", "O"} else {(False, False)}
        )
    else:
        assert seen["stub"] == set()


# ── Re-redteam @ 11f84250: Plotly property-colour atom batching ──────


def _mof_extxyz_with_charges(tmp_path: Path, minor_elem: str):
    """MOF loaded from extxyz carrying an ``array:charges`` atom property.

    The display minor flag is written on the bundle's raw atoms (loader
    disorder provenance ``_is_minor``), so the public ``prepare_render`` +
    ``AtomPropertyColorSpec`` path resolves both the property colours and the
    mixed major/minor atom set.
    """
    ase_io = pytest.importorskip("ase.io")
    atoms = ase_io.read(MOF)
    atoms.arrays["charge"] = np.linspace(-1.0, 1.0, len(atoms))
    path = tmp_path / "mof_charges.extxyz"
    ase_io.write(path, atoms, format="extxyz")
    loaded = load_structure_input(path, frame_indices=[0])
    bundle = loaded.frames[0].bundle
    for atom in bundle.raw_atoms:
        atom["_is_minor"] = atom.get("elem") == minor_elem
    bundle.scene_cache.clear()
    return loaded


def _plotly_atom_visibility(plan, style):
    from mat_viewer.render.style.core import _style_trace_dicts

    traces = _plotly_trace_dicts(plan)
    styled = _style_trace_dicts(traces, style)
    seen = {"atom": set(), "bond": set(), "stub": set()}
    for trace in styled:
        name = str(trace.get("name", ""))
        if name.startswith("atom property") or name.startswith("atom group override"):
            group = "atom"
        else:
            group = _trace_group(trace)
        if group not in seen:
            continue
        meta = trace.get("meta") or {}
        assert "mv_minor" in meta, (group, meta)
        assert meta.get("mv_role") == ("bond" if group in {"bond", "stub"} else "atom")
        seen[group].add((bool(meta["mv_minor"]), trace.get("visible", True)))
    return seen


@pytest.mark.parametrize("minor_elem", ["Zn", "O", "C"])
@pytest.mark.parametrize(
    "atom_groups",
    [None, [{"selector": {"elements": ["O"]}, "color": "#FF00FF"}]],
    ids=["property", "property+override"],
)
def test_plotly_property_colour_batches_keep_minor_atoms(
    tmp_path, minor_elem, atom_groups
):
    """Property-coloured Plotly atom batches must not merge major and minor."""
    pytest.importorskip("plotly")
    from mat_viewer.properties import AtomPropertyColorSpec

    loaded = _mof_extxyz_with_charges(tmp_path, minor_elem)
    plan = prepare_render(
        loaded,
        view={"display": "unit_cell"},
        render={"backend": "plotly", "fade_periodic_bonds": True},
        atom_property_color=AtomPropertyColorSpec(fields=("array:charges",)),
        atom_groups=atom_groups,
    )
    assert plan.metadata.get("atom_property_color")
    atom_primitives = [
        primitive
        for primitive in plan.viewports[0].primitives
        if primitive.metadata.get("kind") == "atom"
    ]
    assert {p.metadata.get("mv_minor") for p in atom_primitives} == {True, False}

    seen = _plotly_atom_visibility(plan, {"show_minor_only": True})
    # Minor atoms stay visible together with their minor bonds/stubs; major
    # atoms are hidden. No empty cell with floating minor bonds/stubs.
    assert seen["atom"] == {(True, True), (False, False)}, seen["atom"]
    assert seen["bond"] == {(True, True), (False, False)}, seen["bond"]
    assert seen["stub"] == (
        {(True, True)} if minor_elem in {"Zn", "O"} else {(False, False)}
    ), seen["stub"]
