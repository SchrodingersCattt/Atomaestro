"""Recolour partitions inherit the figure quality choice.

A scene above 2,000 atoms used to decide screen-space markers from the
partition's own atom count. Bonds already followed ``force_quality``, so
a recolour drew scatter atoms against world-unit bond meshes.
"""

from __future__ import annotations

import numpy as np

from mat_viewer.loader import build_empty_bundle
from mat_viewer.presets import DEFAULT_STYLE
from mat_viewer.render.cache import _partition_uses_fast
from mat_viewer.render.geometry_entities import mesh_entity
from mat_viewer.renderer import build_figure, build_row_figure

_ATOM_COUNT = 2001
# Stored reference radius; ball-and-stick draws 0.20 of it (0.75 Å).
_REFERENCE_RADIUS = 3.75
_RADIUS = 0.75


def test_partition_fast_flag_follows_the_caller_choice():
    assert _partition_uses_fast(False, "mesh", {}) is False
    assert _partition_uses_fast(True, "mesh", {}) is True
    assert _partition_uses_fast(False, "flat", {}) is True
    assert _partition_uses_fast(False, "mesh", {"fast_rendering": True}) is True


def _dense_scene(*, count: int = _ATOM_COUNT):
    scene = build_empty_bundle().scene
    scene["display_mode"] = "cluster"
    scene["draw_atoms"] = [
        {
            "label": f"C{index}",
            "elem": "C",
            "cart": [float(index) * 3.0, 0.0, 0.0],
            "atom_radius": _REFERENCE_RADIUS,
            "color": "#555555",
            "color_light": "#888888",
            "is_minor": False,
            "occ": 1.0,
            "instance_id": f"c{index}",
        }
        for index in range(count)
    ]
    scene["bonds"] = [
        {
            "i": 0,
            "j": 1,
            "start": [0.0, 0.0, 0.0],
            "end": [3.0, 0.0, 0.0],
            "color_i": "#555555",
            "color_j": "#555555",
        }
    ]
    return scene


def _style(**extra):
    return {
        **DEFAULT_STYLE,
        "material": "mesh",
        "style": "ball_stick",
        "show_axes": False,
        "show_labels": False,
        "show_unit_cell": False,
        "show_title": False,
        "ortep_lat_steps": 2,
        "ortep_lon_steps": 3,
        **extra,
    }


def _by_role(figure):
    atoms, bonds = [], []
    for trace in figure.data:
        role = (trace.meta or {}).get("mv_role")
        if role == "atom":
            atoms.append(trace)
        elif role == "bond":
            bonds.append(trace)
    return atoms, bonds


def _vertex_count(traces) -> int:
    return sum(len(trace.x) for trace in traces)


def _origin_radius(traces) -> float:
    near = []
    for trace in traces:
        coords = np.column_stack(
            [
                np.asarray(trace.x, dtype=float),
                np.asarray(trace.y, dtype=float),
                np.asarray(trace.z, dtype=float),
            ]
        )
        norms = np.linalg.norm(coords, axis=1)
        selected = norms[norms < 1.5]
        if selected.size:
            near.append(selected)
    radial = np.concatenate(near)
    return float(radial.max())


def _recolour_styles():
    group = [{"id": "all", "selector": {"all": True}, "color": "#112233"}]
    return {
        "atom_groups": _style(atom_groups=group),
        "style_overrides": _style(
            style_overrides={"c0": {"kind": "atom", "color": "#aa6688"}}
        ),
        "entity_defaults": _style(entity_defaults={"atom": {"color": "#336699"}}),
    }


def test_recolour_partitions_keep_world_meshes_above_the_atom_threshold():
    scene = _dense_scene()
    modes = _recolour_styles()
    counts = {}
    for name, style in modes.items():
        figure = build_figure(scene, style, include_interaction_traces=False)
        atoms, bonds = _by_role(figure)
        assert atoms and bonds
        assert {trace.type for trace in atoms} == {"mesh3d"}
        assert {trace.type for trace in bonds} == {"mesh3d"}
        counts[name] = (_vertex_count(atoms), _vertex_count(bonds))
        assert abs(_origin_radius(atoms) - _RADIUS) < 1e-3
    assert len(set(counts.values())) == 1
    assert counts["atom_groups"][0] > _ATOM_COUNT

    row = build_row_figure(
        [(scene, modes["atom_groups"]), (scene, modes["entity_defaults"])]
    )
    row_atoms, row_bonds = _by_role(row)
    assert row_atoms and row_bonds
    assert {trace.type for trace in row_atoms} == {"mesh3d"}
    assert {trace.type for trace in row_bonds} == {"mesh3d"}
    assert _vertex_count(row_atoms) == counts["atom_groups"][0] * 2


def test_opt_in_fast_fallback_stays_consistent_across_partitions():
    scene = _dense_scene()
    style = _recolour_styles()["atom_groups"]
    figure = build_figure(
        scene, style, force_quality=False, include_interaction_traces=False
    )
    atoms, bonds = _by_role(figure)
    assert {trace.type for trace in atoms} == {"scatter3d"}
    assert {trace.type for trace in bonds} == {"scatter3d"}
    assert _vertex_count(atoms) == _ATOM_COUNT
    size = float(np.max(np.asarray(atoms[0].marker.size, dtype=float)))
    assert size > _RADIUS

    fast = build_figure(
        scene,
        _style(fast_rendering=True, atom_groups=style["atom_groups"]),
        include_interaction_traces=False,
    )
    fast_atoms, fast_bonds = _by_role(fast)
    assert {trace.type for trace in fast_atoms} == {"scatter3d"}
    assert {trace.type for trace in fast_bonds} == {"scatter3d"}


def test_geometry_entities_keep_partition_meshes_when_fast_fallback_is_off():
    scene = _dense_scene()
    scene["geometry_entities"] = [
        mesh_entity(
            [[0, 0, -1], [1, 0, -1], [0, 1, -1]],
            [[0, 1, 2]],
            name="occluder",
        )
    ]
    style = _style(
        style="ball",
        atom_groups=[{"id": "all", "selector": {"all": True}, "color": "#112233"}],
    )
    figure = build_figure(
        scene, style, force_quality=False, include_interaction_traces=False
    )
    atoms, _bonds = _by_role(figure)
    assert atoms
    assert {trace.type for trace in atoms} == {"mesh3d"}


def test_flat_partition_stays_screen_space_beside_mesh_atoms():
    scene = _dense_scene()
    style = _style(
        atom_groups=[
            {"id": "one", "selector": {"labels": ["C0"]}, "material": "flat"},
            {"id": "rest", "selector": {"all": True}, "color": "#225588"},
        ]
    )
    figure = build_figure(scene, style, include_interaction_traces=False)
    atoms, bonds = _by_role(figure)
    mesh_atoms = [trace for trace in atoms if trace.type == "mesh3d"]
    scatter_atoms = [trace for trace in atoms if trace.type == "scatter3d"]
    assert mesh_atoms and scatter_atoms
    assert _vertex_count(scatter_atoms) == 1
    assert _vertex_count(mesh_atoms) > _ATOM_COUNT
    assert {trace.type for trace in bonds} == {"mesh3d"}


def test_camera_zoom_keeps_partition_mesh_radii():
    scene = _dense_scene(count=2)
    style = _recolour_styles()["atom_groups"]
    near = build_figure(
        scene,
        {**style, "camera_eye_distance": 1.2},
        include_interaction_traces=False,
    )
    far = build_figure(
        scene,
        {**style, "camera_eye_distance": 4.0},
        include_interaction_traces=False,
    )
    near_atoms, _near_bonds = _by_role(near)
    far_atoms, _far_bonds = _by_role(far)
    assert {trace.type for trace in near_atoms} == {"mesh3d"}
    assert abs(_origin_radius(near_atoms) - _origin_radius(far_atoms)) < 1e-6
    np.testing.assert_allclose(
        np.asarray(near_atoms[0].x), np.asarray(far_atoms[0].x)
    )
