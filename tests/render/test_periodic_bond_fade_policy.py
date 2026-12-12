"""Periodic fade stubs: per-component gate, two-endpoint policy, CLI wiring.

Synthetic scenes carry exactly the fields ``build_bundle_scene`` provides to
the fade (``M``, ``display_mode``, ``connectivity_rank``, drawn atoms with
``_source_index`` / ``_image_shift``, canonical bond records, and canonical
source atoms stamped with ``_periodic_component_rank``), so each case pins
one rule without depending on MolCrysKit's bond perception.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from mat_viewer.render.contracts import CameraSpec
from mat_viewer.render.periodic_fade import (
    PERIODIC_FADE_RAMP,
    outward_periodic_stubs,
    plotly_periodic_fade_traces,
    stub_base_opacity,
    stub_endpoints,
)
from mat_viewer.render.planning import prepare_render

EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "periodic_bond_fade"
CHAIN = EXAMPLES / "perovskite_1d_chain.cif"


def _record(left, right, shift, fracs, lattice):
    vector = (
        np.asarray(fracs[right], dtype=float)
        + np.asarray(shift, dtype=float)
        - np.asarray(fracs[left], dtype=float)
    ) @ lattice
    return {
        "left": left,
        "right": right,
        "right_image_shift": list(shift),
        "source_right_image_shift": list(shift),
        "vector": vector.tolist(),
        "distance": float(np.linalg.norm(vector)),
        "role": "covalent",
    }


def _synthetic_scene(lattice, sites, bonds, ranks, *, atom_extra=None):
    """``sites``: [(elem, frac)]; ``bonds``: [(left, right, image)]; per-site ranks."""
    lattice = np.asarray(lattice, dtype=float)
    atom_extra = atom_extra or {}
    fracs = [frac for _, frac in sites]
    draw_atoms = []
    for index, (elem, frac) in enumerate(sites):
        atom = {
            "elem": elem,
            "element": elem,
            "label": f"{elem}{index + 1}",
            "frac": list(frac),
            "cart": (np.asarray(frac, dtype=float) @ lattice).tolist(),
            "color": "#808080",
            "occ": 1.0,
            "is_minor": False,
            "is_disordered": False,
            "_source_index": index,
            "_image_shift": (0, 0, 0),
        }
        atom.update(atom_extra.get(index, {}))
        draw_atoms.append(atom)
    sources = [
        {**atom, "_periodic_component_rank": rank}
        for atom, rank in zip(draw_atoms, ranks)
    ]
    drawn_bonds = [
        {
            "i": left,
            "j": right,
            "start": list(draw_atoms[left]["cart"]),
            "end": list(draw_atoms[right]["cart"]),
        }
        for left, right, shift in bonds
        if tuple(shift) == (0, 0, 0)
    ]
    return {
        "M": lattice.tolist(),
        "pbc": (True, True, True),
        "display_mode": "unit_cell",
        "connectivity_rank": max(ranks),
        "show_hydrogen": True,
        "style": {},
        "draw_atoms": draw_atoms,
        "bonds": drawn_bonds,
        "_canonical_source_atoms": sources,
        "_canonical_bond_records": [
            _record(left, right, shift, fracs, lattice) for left, right, shift in bonds
        ],
    }


def _camera(scene):
    center = np.mean([atom["cart"] for atom in scene["draw_atoms"]], axis=0)
    return CameraSpec(
        position=tuple(float(v) for v in center + np.array([14.0, 11.0, 9.0])),
        target=tuple(float(v) for v in center),
        up=(0.0, 0.0, 1.0),
        projection="orthographic",
        ortho_scale=12.0,
        near=0.1,
        far=200.0,
    )


def _plan(scene, *, atom_groups=None, **render):
    return prepare_render(
        scene,
        camera=_camera(scene),
        render={
            "width": 160,
            "height": 120,
            "show_cell": False,
            "fade_periodic_bonds": True,
            **render,
        },
        atom_groups=atom_groups,
    )


def _primitives(plan):
    return [p for viewport in plan.viewports for p in viewport.primitives]


def _stub_primitives(plan):
    return [
        p for p in _primitives(plan) if str(p.semantic_id).startswith("periodic_fade:")
    ]


def _pairs(stubs):
    return {(s.start_source_index, s.partner_source_index) for s in stubs}


# ── P1-1: per-component rank ─────────────────────────────────────────────

ORTHO = np.diag([6.0, 8.0, 5.0])


def _mixed_rank_scene():
    """1-D Pb–I chain along c (rank 1) plus a discrete N–C cation (rank 0).

    The cation's N–C bond crosses the a face (C sits in the +a image), so a
    scene-wide rank gate would extend it like a chain bond.
    """
    sites = [
        ("Pb", (0.5, 0.5, 0.0)),
        ("I", (0.5, 0.5, 0.5)),
        ("N", (0.95, 0.2, 0.3)),
        ("C", (0.15, 0.2, 0.3)),
    ]
    bonds = [(0, 1, (0, 0, 0)), (1, 0, (0, 0, 1)), (2, 3, (1, 0, 0))]
    return _synthetic_scene(ORTHO, sites, bonds, ranks=[1, 1, 0, 0])


def test_mixed_rank_only_the_periodic_component_extends():
    scene = _mixed_rank_scene()
    assert scene["connectivity_rank"] == 1
    stubs = outward_periodic_stubs(scene)
    assert _pairs(stubs) == {(0, 1)}
    (stub,) = stubs
    assert stub.partner_image == (0, 0, -1)
    end_frac = np.asarray(stub.end) @ np.linalg.inv(ORTHO)
    assert end_frac == pytest.approx([0.5, 0.5, -0.5], abs=1e-9)


def test_mixed_rank_gate_is_what_removes_the_cation_stubs():
    """Control: stamping the cation as periodic brings its face-crossing stubs back."""
    scene = _mixed_rank_scene()
    for source in scene["_canonical_source_atoms"][2:]:
        source["_periodic_component_rank"] = 1
    assert _pairs(outward_periodic_stubs(scene)) == {(0, 1), (2, 3), (3, 2)}


def test_mixed_rank_render_plan_and_plotly_skip_discrete_cation():
    scene = _mixed_rank_scene()
    stubs = _stub_primitives(_plan(scene))
    assert len(stubs) == 1
    assert stubs[0].metadata["atom_indices"] == [0]
    traces = plotly_periodic_fade_traces(scene, {"fade_periodic_bonds": True})
    control = _mixed_rank_scene()
    for source in control["_canonical_source_atoms"][2:]:
        source["_periodic_component_rank"] = 1
    control_traces = plotly_periodic_fade_traces(control, {"fade_periodic_bonds": True})

    def vertices(items):
        return sum(len(trace["x"]) for trace in items)

    assert traces
    assert vertices(control_traces) == 3 * vertices(traces)


def test_unstamped_site_has_no_known_rank_and_does_not_extend():
    scene = _mixed_rank_scene()
    for source in scene["_canonical_source_atoms"]:
        source.pop("_periodic_component_rank")
    assert outward_periodic_stubs(scene) == []


# ── P1-2: two-endpoint visibility / opacity ──────────────────────────────


def _chain_scene(partner_elem="I", **partner_fields):
    """Rank-1 chain along c whose only stub runs from site 0 to a site-1 image."""
    sites = [("Pb", (0.5, 0.5, 0.0)), (partner_elem, (0.5, 0.5, 0.5))]
    bonds = [(0, 1, (0, 0, 0)), (1, 0, (0, 0, 1))]
    return _synthetic_scene(
        np.diag([6.0, 6.0, 5.0]),
        sites,
        bonds,
        ranks=[1, 1],
        atom_extra={1: partner_fields},
    )


LOW_OCC = {"is_disordered": True, "occ": 0.3, "dg": "1", "da": "A"}


def test_low_occupancy_partner_sets_stub_base_opacity():
    scene = _chain_scene(**LOW_OCC)
    (stub,) = outward_periodic_stubs(scene)
    start, partner = stub_endpoints(scene, stub)
    assert start["elem"] == "Pb" and partner["elem"] == "I"
    assert stub_base_opacity(start, partner, {"disorder": "opacity"}) == pytest.approx(0.3)
    assert stub_base_opacity(start, partner, {"disorder": "none"}) == pytest.approx(1.0)
    # Endpoint order does not matter: the policy is symmetric.
    assert stub_base_opacity(partner, start, {"disorder": "opacity"}) == pytest.approx(0.3)


def test_disordered_coordination_polymer_stub_matches_ordinary_bond():
    scene = _chain_scene(**LOW_OCC)
    plan = _plan(scene, periodic_bond_opacity=0.5, disorder="opacity")
    bond_alphas = {
        round(float(p.rgba[3]), 6)
        for p in _primitives(plan)
        if (p.metadata or {}).get("kind") == "bond"
    }
    assert bond_alphas == {0.3}
    (stub,) = _stub_primitives(plan)
    base, tip = stub.metadata[PERIODIC_FADE_RAMP]
    # The fade multiplies the ordinary two-endpoint bond opacity.
    assert base == pytest.approx(0.3)
    assert tip == pytest.approx(0.3 * 0.5)

    opaque = _plan(scene, periodic_bond_opacity=0.5, disorder="none")
    (stub,) = _stub_primitives(opaque)
    assert stub.metadata[PERIODIC_FADE_RAMP] == pytest.approx((1.0, 0.5))


def test_minor_partner_makes_the_stub_minor():
    scene = _chain_scene(**LOW_OCC, is_minor=True)
    (stub,) = _stub_primitives(_plan(scene))
    assert stub.metadata["mv_minor"] is True
    traces = plotly_periodic_fade_traces(scene, {"fade_periodic_bonds": True})
    assert traces and all(trace["meta"]["mv_minor"] is True for trace in traces)


def test_zero_occupancy_partner_emits_no_stub():
    scene = _chain_scene(is_disordered=True, occ=0.0)
    assert outward_periodic_stubs(scene)
    assert _stub_primitives(_plan(scene, disorder="opacity")) == []


def test_hidden_hydrogen_partner_gets_no_stub():
    scene = _chain_scene(partner_elem="H")
    (stub,) = outward_periodic_stubs(scene, style={"show_hydrogen": True})
    assert stub.partner_source_index == 1
    assert outward_periodic_stubs(scene, style={"show_hydrogen": False}) == []
    assert _stub_primitives(_plan(scene, show_hydrogen=True))
    assert _stub_primitives(_plan(scene, show_hydrogen=False)) == []
    assert (
        plotly_periodic_fade_traces(
            scene, {"fade_periodic_bonds": True, "show_hydrogen": False}
        )
        == []
    )


def test_atom_group_hidden_partner_gets_no_stub():
    scene = _chain_scene(partner_elem="H")
    hide_h = [{"id": "h", "selector": {"elements": ["H"]}, "visible": False}]
    assert _stub_primitives(_plan(scene, show_hydrogen=True, atom_groups=hide_h)) == []


def test_scene_without_hydrogens_hides_undrawn_hydrogen_partner():
    """Partner falls back to the canonical source atom when no replica is drawn."""
    scene = _chain_scene(partner_elem="H")
    scene["draw_atoms"] = scene["draw_atoms"][:1]
    scene["bonds"] = []
    scene["show_hydrogen"] = False
    assert outward_periodic_stubs(scene) == []
    scene["show_hydrogen"] = True
    (stub,) = outward_periodic_stubs(scene)
    assert stub.partner_atom_index is None
    assert stub_endpoints(scene, stub)[1]["elem"] == "H"


# ── Triclinic cell ───────────────────────────────────────────────────────


def _triclinic_lattice():
    a, b, c = 5.0, 6.0, 7.0
    alpha, beta, gamma = np.radians([80.0, 95.0, 105.0])
    c_x = c * np.cos(beta)
    c_y = c * (np.cos(alpha) - np.cos(beta) * np.cos(gamma)) / np.sin(gamma)
    return np.array(
        [
            [a, 0.0, 0.0],
            [b * np.cos(gamma), b * np.sin(gamma), 0.0],
            [c_x, c_y, np.sqrt(c * c - c_x * c_x - c_y * c_y)],
        ]
    )


def _triclinic_scene():
    """Rank-1 chain along [110] of a triclinic cell."""
    sites = [("Pb", (0.2, 0.3, 0.5)), ("I", (0.7, 0.8, 0.5))]
    bonds = [(0, 1, (0, 0, 0)), (1, 0, (1, 1, 0))]
    return _synthetic_scene(_triclinic_lattice(), sites, bonds, ranks=[1, 1])


def test_triclinic_chain_stubs_leave_through_the_skewed_faces():
    scene = _triclinic_scene()
    lattice = np.asarray(scene["M"])
    inverse = np.linalg.inv(lattice)
    stubs = {(s.start_source_index, s.partner_image): s for s in outward_periodic_stubs(scene)}
    assert set(stubs) == {(0, (-1, -1, 0)), (1, (1, 1, 0))}
    step = np.array([0.5, 0.5, 0.0]) @ lattice
    left, right = stubs[(0, (-1, -1, 0))], stubs[(1, (1, 1, 0))]
    assert np.subtract(left.end, left.start) == pytest.approx(-step)
    assert np.subtract(right.end, right.start) == pytest.approx(step)
    assert np.asarray(left.end) @ inverse == pytest.approx([-0.3, -0.2, 0.5])
    assert np.asarray(right.end) @ inverse == pytest.approx([1.2, 1.3, 0.5])
    ramps = [p.metadata[PERIODIC_FADE_RAMP] for p in _stub_primitives(_plan(scene))]
    assert ramps == [pytest.approx((1.0, 0.0))] * 2


def test_triclinic_drawn_image_bond_suppresses_its_stub():
    scene = _triclinic_scene()
    lattice = np.asarray(scene["M"])
    image = dict(scene["draw_atoms"][1])
    image["_image_shift"] = (-1, -1, 0)
    image["cart"] = ((np.array([0.7, 0.8, 0.5]) - [1, 1, 0]) @ lattice).tolist()
    scene["draw_atoms"].append(image)
    scene["bonds"].append(
        {"i": 0, "j": 2, "start": scene["draw_atoms"][0]["cart"], "end": image["cart"]}
    )
    stubs = outward_periodic_stubs(scene)
    assert {(s.start_source_index, s.partner_image) for s in stubs} == {(1, (1, 1, 0))}


# ── CLI wiring ───────────────────────────────────────────────────────────


def _render_args(*extra):
    from mat_viewer.cli import _build_render_parser

    parser = argparse.ArgumentParser()
    render = _build_render_parser(parser.add_subparsers())
    return render.parse_args([str(CHAIN), "-o", "chain.png", *extra])


def test_cli_fade_fields_are_validated():
    from mat_viewer.render.cli_controls import periodic_fade_render_fields

    assert periodic_fade_render_fields(_render_args()) == {
        "fade_periodic_bonds": False,
        "periodic_bond_opacity": 0.0,
    }
    fields = periodic_fade_render_fields(
        _render_args("--fade-periodic-bonds", "--periodic-bond-opacity", "0.25")
    )
    assert fields == {"fade_periodic_bonds": True, "periodic_bond_opacity": 0.25}
    with pytest.raises(ValueError, match="--periodic-bond-opacity"):
        periodic_fade_render_fields(_render_args("--periodic-bond-opacity", "1.5"))


def test_fade_flag_keeps_the_general_renderer():
    from mat_viewer.render.fast_cli import render_batch_if_selected

    assert (
        render_batch_if_selected(_render_args("--fade-periodic-bonds"), install_command="")
        is None
    )
    with pytest.raises(ValueError, match="--fade-periodic-bonds"):
        render_batch_if_selected(
            _render_args("--fade-periodic-bonds", "--renderer", "batch"),
            install_command="",
        )


@pytest.mark.parametrize("fade", [True, False])
def test_mat_vis_render_forwards_fade_flags_to_render_plan(
    tmp_path, monkeypatch, capsys, fade
):
    """``mat-vis render --fade-periodic-bonds`` reaches RenderSpec and the plan."""
    import mat_viewer.agent as agent_module
    import mat_viewer.capabilities as capability_module
    from mat_viewer.cli import main
    from mat_viewer.render.contracts import RENDER_RESULT_SCHEMA

    captured: dict[str, object] = {}

    def fake_render(structure, **kwargs):
        captured.update(kwargs, structure=structure)
        Path(kwargs["output"]).write_bytes(b"\x89PNG-test")
        return SimpleNamespace(
            schema=RENDER_RESULT_SCHEMA,
            backend="cpu",
            format="png",
            width=64,
            height=48,
            plan_sha256="plan",
            output_sha256="output",
            warnings=(),
            metadata={},
        )

    monkeypatch.setattr(capability_module.CapabilitySpec, "available", lambda self: True)
    monkeypatch.setattr(agent_module, "render", fake_render)
    flags = ["--fade-periodic-bonds", "--periodic-bond-opacity", "0.25"] if fade else []
    main(
        [
            "render",
            str(CHAIN),
            "-o",
            str(tmp_path / "chain.png"),
            "--backend",
            "cpu",
            "--view",
            "unit_cell",
            *flags,
            "--json",
        ]
    )
    assert json.loads(capsys.readouterr().out)["ok"] is True
    spec = captured["render_spec"]
    assert spec.fade_periodic_bonds is fade
    assert spec.periodic_bond_opacity == pytest.approx(0.25 if fade else 0.0)
    plan = prepare_render(
        captured["structure"],
        view=captured["view"],
        camera=captured["camera"],
        render=spec,
    )
    ramps = [p.metadata[PERIODIC_FADE_RAMP] for p in _stub_primitives(plan)]
    if fade:
        assert ramps
        assert all(tip == pytest.approx(0.25) for _, tip in ramps)
    else:
        assert ramps == []


def test_mat_vis_render_check_reports_fade_fields(monkeypatch, capsys, tmp_path):
    import mat_viewer.capabilities as capability_module
    from mat_viewer.cli import main

    monkeypatch.setattr(capability_module.CapabilitySpec, "available", lambda self: True)
    main(
        [
            "render",
            str(CHAIN),
            "-o",
            str(tmp_path / "chain.png"),
            "--fade-periodic-bonds",
            "--periodic-bond-opacity",
            "0.4",
            "--check",
            "--json",
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["render"]["fade_periodic_bonds"] is True
    assert payload["render"]["periodic_bond_opacity"] == pytest.approx(0.4)
