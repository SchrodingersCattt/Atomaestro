"""Molecule-scoped bond rules preserve depth-aware mixed rendering."""

import numpy as np
import pytest

from mat_viewer.app.callbacks_editors import _build_bond_groups
from mat_viewer.app.editor_tables import _bond_selector_kind
from mat_viewer.app.normalizers import _normalize_bond_group
from mat_viewer.render.cli_groups import parse_group_arguments
from mat_viewer.render.contracts import CameraSpec
from mat_viewer.render.cpu.raster import render_rgba
from mat_viewer.render.planning import prepare_render
from mat_viewer.style.bond_groups import bond_groups_cache_key, bond_matches_selector


def test_molecule_selector_uses_source_identity_and_requires_both_endpoints():
    atoms = [
        {"elem": "C", "_source_molecule_index": 7, "_molecule_index": 9},
        {"elem": "N", "_source_molecule_index": 7},
        {"elem": "C", "_molecule_index": 8},
        {"elem": "N", "molecule_index": 8},
        {"elem": "O"},
    ]
    selected = {"molecule_indices": [7, 8]}
    assert bond_matches_selector({"i": 0, "j": 1}, selected, atoms=atoms)
    assert bond_matches_selector({"left_global_index": 2, "right_global_index": 3}, selected, atoms=atoms)
    assert not bond_matches_selector({"i": 1, "j": 2}, selected, atoms=atoms)
    assert not bond_matches_selector({"i": 1, "j": 4}, selected, atoms=atoms)
    assert not bond_matches_selector({"i": 0, "j": 10}, selected, atoms=atoms)
    assert not bond_matches_selector({"i": 0, "j": 1}, {"molecule_indices": []}, atoms=atoms)
    assert bond_matches_selector({"i": 0, "j": 1}, {"molecule_indices": [7], "between_elements": ["C", "N"]}, atoms=atoms)
    assert not bond_matches_selector({"i": 0, "j": 1}, {"molecule_indices": [8], "between_elements": ["C", "N"]}, atoms=atoms)


def test_molecule_selector_survives_cli_state_editor_and_cache():
    group = parse_group_arguments([["molecule:7,8", "opacity=0.25"]], kind="bond")[0]
    assert group["selector"] == {"molecule_indices": [7, 8]}
    normalized = _normalize_bond_group(group, existing_ids=set())
    assert normalized["selector"] == group["selector"]
    assert _bond_selector_kind(normalized["selector"]) == "molecule"
    edited = _build_bond_groups(
        color_ids=[{"group_id": "x"}], visibles=[["yes"]], colors=["#555555"],
        kinds=["molecule"], elements_lists=[[]], molecule_values=["7, 8"],
        opacities=[0.25], radius_scales=[1],
        existing_groups=[{"id": "x", "selector": {"molecule_indices": [7], "between_elements": ["C", "N"]}, "style": "wireframe"}],
    )
    assert edited[0]["selector"] == {"molecule_indices": [7, 8], "between_elements": ["C", "N"]}
    assert edited[0]["style"] == "wireframe"
    pending = _normalize_bond_group({"selector": {"molecule_indices": []}}, existing_ids=set())
    assert pending["selector"] == {"molecule_indices": []}
    pending_and_element = _normalize_bond_group({"selector": {"molecule_indices": [], "between_elements": ["C", "N"]}}, existing_ids=set())
    assert pending_and_element["selector"]["molecule_indices"] == []
    assert not bond_matches_selector({"i": 0, "j": 1}, pending_and_element["selector"], atoms=[{"elem": "C"}, {"elem": "N"}])
    assert bond_groups_cache_key([group]) != bond_groups_cache_key([
        {**group, "selector": {"molecule_indices": [8]}}
    ])
    assert bond_groups_cache_key([{"selector": {"between_elements": ["C", "N"]}}]) != bond_groups_cache_key([
        {"selector": {"between_elements": ["C", "N"], "molecule_indices": []}}
    ])


def test_mixed_molecule_rules_style_atoms_and_bonds_independently():
    scene = {
        "atoms": [
            {"elem": "C", "cart": [0, 0, 0], "_molecule_index": 0},
            {"elem": "N", "cart": [1, 0, 0], "_molecule_index": 0},
            {"elem": "C", "cart": [0, 2, 0], "_molecule_index": 1},
            {"elem": "N", "cart": [1, 2, 0], "_molecule_index": 1},
        ],
        "bonds": [{"i": 0, "j": 1}, {"i": 2, "j": 3}],
    }
    atom_groups = parse_group_arguments([["molecule:0", "opacity=0.2"]], kind="atom")
    bond_groups = parse_group_arguments([["molecule:0", "opacity=0.2"]], kind="bond")
    plan = prepare_render(scene, render={"show_cell": False}, atom_groups=atom_groups, bond_groups=bond_groups)
    for primitive in plan.primitives:
        if primitive.metadata.get("kind") == "atom":
            expected = 0.2 if primitive.metadata["atom_index"] < 2 else 1.0
            assert primitive.rgba[3] == pytest.approx(expected)
        if primitive.metadata.get("kind") == "bond":
            expected = 0.2 if primitive.metadata["atom_indices"][0] < 2 else 1.0
            assert primitive.rgba[3] == pytest.approx(expected)


def test_translucent_molecule_respects_foreground_and_background_depth():
    camera = CameraSpec(position=(0, 0, 5), target=(0, 0, 0), up=(0, 1, 0),
                        projection="orthographic", near=0.5, far=20, ortho_scale=1.2)
    focus = {"elem": "C", "color": "#FF0000", "cart": [0, 0, 0], "_molecule_index": 1}
    context = {"elem": "O", "color": "#0000FF", "cart": [0, 0, 1], "_molecule_index": 0}
    options = {"width": 96, "height": 96, "representation": "ball", "show_cell": False}
    groups = [{"selector": {"molecule_indices": [0]}, "opacity": 0.2}]
    alone = render_rgba(prepare_render({"atoms": [focus]}, camera=camera, render=options))[48, 48]
    in_front = render_rgba(prepare_render({"atoms": [focus, context]}, camera=camera, render=options, atom_groups=groups))[48, 48]
    context["cart"] = [0, 0, -1]
    behind = render_rgba(prepare_render({"atoms": [focus, context]}, camera=camera, render=options, atom_groups=groups))[48, 48]
    assert np.array_equal(behind, alone)
    assert not np.array_equal(in_front, alone)
    assert int(in_front[2]) > int(alone[2])


@pytest.mark.parametrize("bond_style", ["stick", "wireframe"])
def test_translucent_bond_is_depth_tested_against_opaque_molecule(bond_style):
    camera = CameraSpec(position=(0, 0, 5), target=(0, 0, 0), up=(0, 1, 0),
                        projection="orthographic", near=0.5, far=20, ortho_scale=1.2)
    focus = {"elem": "C", "color": "#FF0000", "cart": [0, 0, 0], "_molecule_index": 1}
    end_a = {"elem": "O", "color": "#0000FF", "cart": [-0.9, 0, 1], "_molecule_index": 0}
    end_b = {"elem": "O", "color": "#0000FF", "cart": [0.9, 0, 1], "_molecule_index": 0}
    options = {"width": 96, "height": 96, "representation": "ball_stick", "show_cell": False}
    group = [{"selector": {"molecule_indices": [0]}, "opacity": 0.2, "style": bond_style}]
    alone = render_rgba(prepare_render({"atoms": [focus]}, camera=camera, render=options))[48, 48]
    scene = {"atoms": [focus, end_a, end_b], "bonds": [{"i": 1, "j": 2}]}
    in_front = render_rgba(prepare_render(scene, camera=camera, render=options, bond_groups=group))[48, 48]
    end_a["cart"][2] = end_b["cart"][2] = -1
    behind = render_rgba(prepare_render(scene, camera=camera, render=options, bond_groups=group))[48, 48]
    assert np.array_equal(behind, alone)
    assert not np.array_equal(in_front, alone)
    assert int(in_front[2]) > int(alone[2])
