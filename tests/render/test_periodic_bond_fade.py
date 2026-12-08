"""Display-only fade for bonds with a non-zero lattice image shift."""

from __future__ import annotations

from pathlib import Path

import pytest

from mat_viewer.loader import build_bundle_scene
from mat_viewer.loader.structure_input import load_structure_input
from mat_viewer.presets import DEFAULT_STYLE
from mat_viewer.render.planning import prepare_render
from mat_viewer.style.disorder import (
    bond_effective_opacity,
    bond_has_image_shift,
)

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_periodic_cc_wrapped.extxyz"
MOF = (
    Path(__file__).resolve().parents[2]
    / "examples"
    / "periodic_bond_fade"
    / "mof_pcu_framework.cif"
)


def _unit_cell_scene(path: Path):
    loaded = load_structure_input(path)
    return build_bundle_scene(
        loaded.frames[0].bundle,
        display_mode="unit_cell",
        include_boundary_replicas=False,
    )


def test_default_style_keeps_periodic_fade_off():
    assert DEFAULT_STYLE["fade_periodic_bonds"] is False
    assert DEFAULT_STYLE["periodic_bond_opacity"] == pytest.approx(0.35)


def test_image_shift_bonds_fade_when_enabled_intra_cell_stay_full():
    scene = {
        "bonds": [
            {"right_image_shift": (0, 0, 0), "is_minor": False},
            {"right_image_shift": (1, 0, 0), "is_minor": False},
            {"right_image_shift": (0, -1, 0), "is_minor": False},
        ]
    }
    style_off = {**DEFAULT_STYLE, "fade_periodic_bonds": False}
    style_on = {
        **DEFAULT_STYLE,
        "fade_periodic_bonds": True,
        "periodic_bond_opacity": 0.35,
    }
    assert bond_effective_opacity(scene["bonds"][0], style_off) == pytest.approx(1.0)
    assert bond_effective_opacity(scene["bonds"][1], style_off) == pytest.approx(1.0)
    assert bond_effective_opacity(scene["bonds"][0], style_on) == pytest.approx(1.0)
    assert bond_effective_opacity(scene["bonds"][1], style_on) == pytest.approx(0.35)
    assert bond_effective_opacity(scene["bonds"][2], style_on) == pytest.approx(0.35)


def test_fade_off_restores_prior_opacity_for_fixture_bonds():
    scene = _unit_cell_scene(FIXTURE)
    image_bonds = [bond for bond in scene["bonds"] if bond_has_image_shift(bond)]
    assert image_bonds
    style_off = {**DEFAULT_STYLE, "fade_periodic_bonds": False}
    style_on = {
        **DEFAULT_STYLE,
        "fade_periodic_bonds": True,
        "periodic_bond_opacity": 0.25,
    }
    for bond in image_bonds:
        assert bond_effective_opacity(bond, style_off) == pytest.approx(1.0)
        assert bond_effective_opacity(bond, style_on) == pytest.approx(0.25)


def test_prepare_render_applies_periodic_fade_to_bond_primitives():
    scene = _unit_cell_scene(FIXTURE)
    off = prepare_render(
        scene,
        render={
            "show_cell": False,
            "fade_periodic_bonds": False,
            "representation": "ball_stick",
        },
    )
    on = prepare_render(
        scene,
        render={
            "show_cell": False,
            "fade_periodic_bonds": True,
            "periodic_bond_opacity": 0.35,
            "representation": "ball_stick",
        },
    )
    off_alphas = [
        primitive.rgba[3]
        for primitive in off.primitives
        if primitive.metadata.get("kind") == "bond"
    ]
    on_alphas = [
        primitive.rgba[3]
        for primitive in on.primitives
        if primitive.metadata.get("kind") == "bond"
    ]
    assert off_alphas
    assert all(alpha == pytest.approx(1.0) for alpha in off_alphas)
    assert on_alphas
    assert all(alpha == pytest.approx(0.35) for alpha in on_alphas)


def test_mof_demo_has_image_and_intra_cell_bonds():
    scene = _unit_cell_scene(MOF)
    image = [bond for bond in scene["bonds"] if bond_has_image_shift(bond)]
    intra = [bond for bond in scene["bonds"] if not bond_has_image_shift(bond)]
    assert image and intra
    style_on = {
        **DEFAULT_STYLE,
        "fade_periodic_bonds": True,
        "periodic_bond_opacity": 0.35,
    }
    assert bond_effective_opacity(image[0], style_on) == pytest.approx(0.35)
    assert bond_effective_opacity(intra[0], style_on) == pytest.approx(1.0)
