"""Views named by (axis, sense, vertical, yaw, pitch): geometry and selection."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
from _viewpoint_helpers import load, write_cif

from mat_viewer.math.rotation import (
    AXIS_VIEW_KEYS,
    admissible_verticals,
    axis_camera_basis,
    axis_tilt_camera,
    default_vertical,
    real_lattice_vectors,
)
from mat_viewer.render.contracts import RenderSpec, ViewSpec
from mat_viewer.render.planning import prepare_render
from mat_viewer.viewpoint import axis_tilt, drawn_from_plan, raster, recommend_view
from mat_viewer.viewpoint.drawn import DrawnScene, screen_basis

ROOT = Path(__file__).resolve().parents[2]
TRICLINIC = np.array([[7.0, 0.0, 0.0], [2.1, 7.9, 0.0], [1.3, 2.2, 9.0]])
CUBE = np.diag([10.0, 10.0, 10.0])


def _drawn(structure, display="unit_cell", *, width=420, height=360, scale=1, **spec):
    plan = prepare_render(
        structure,
        view=ViewSpec(display=display),
        render=RenderSpec(width=width, height=height, scale=scale, show_cell=True, **spec),
    )
    return drawn_from_plan(plan)


def _cube_scene(atoms=((5.0, 5.0, 5.0),), radius=0.5) -> DrawnScene:
    corners = np.array([[x, y, z] for x in (0, 10) for y in (0, 10) for z in (0, 10)], float)
    edges = np.array(
        [
            (corners[i], corners[j])
            for i in range(8)
            for j in range(i + 1, 8)
            if np.count_nonzero(corners[i] != corners[j]) == 1
        ]
    )
    empty = np.empty((0, 3))
    return DrawnScene(
        centers=np.asarray(atoms, float),
        radii=np.full(len(atoms), radius),
        bond_start=empty,
        bond_end=empty,
        bond_radius=np.empty(0),
        bond_atoms=np.empty((0, 2), dtype=np.int64),
        cell_edges=edges,
    )


# --- camera geometry ---------------------------------------------------------


@pytest.mark.parametrize("axis", AXIS_VIEW_KEYS)
@pytest.mark.parametrize("sense", (1, -1))
def test_vertical_edge_is_exactly_vertical_for_every_yaw_and_pitch(axis, sense):
    vectors = real_lattice_vectors(TRICLINIC)
    for vertical in admissible_verticals(TRICLINIC, axis):
        for yaw, pitch in ((0, 0), (2, 2), (-3, 5), (5, -5), (12, 7), (-30, 20)):
            direction, up = axis_tilt_camera(TRICLINIC, axis, sense, vertical, yaw, pitch)
            right, screen_up, _ = screen_basis(direction, up)
            u = vectors[vertical]
            on_screen = (float(u @ right), float(u @ screen_up))
            assert on_screen[1] > 0.0, "up is always +u"
            assert math.degrees(math.atan2(abs(on_screen[0]), on_screen[1])) < 1e-6


def test_yaw_moves_the_camera_toward_screen_right_and_pitch_up():
    for axis in AXIS_VIEW_KEYS:
        base_direction, base_up = axis_tilt_camera(TRICLINIC, axis, 1, None)
        right, screen_up, _ = screen_basis(base_direction, base_up)
        yawed, _ = axis_tilt_camera(TRICLINIC, axis, 1, None, yaw=4.0)
        assert float((yawed - base_direction) @ right) > 0.0
        pitched, _ = axis_tilt_camera(TRICLINIC, axis, 1, None, pitch=4.0)
        assert float((pitched - base_direction) @ screen_up) > 0.0
        left, _ = axis_tilt_camera(TRICLINIC, axis, 1, None, yaw=-4.0)
        assert float((left - base_direction) @ right) < 0.0


def test_tilt_angles_are_exact_for_an_orthogonal_cell():
    direction, _ = axis_tilt_camera(CUBE, "c", 1, "b", yaw=3.0)
    assert math.degrees(math.acos(float(direction @ [0, 0, 1]))) == pytest.approx(3.0)
    direction, _ = axis_tilt_camera(CUBE, "c", 1, "b", pitch=-4.0)
    assert math.degrees(math.acos(float(direction @ [0, 0, 1]))) == pytest.approx(4.0)


def test_default_vertical_convention_uses_real_vectors_only():
    expected = {"a": "c", "a*": "c", "b": "c", "b*": "c", "c": "b", "c*": "b"}
    assert {key: default_vertical(TRICLINIC, key) for key in AXIS_VIEW_KEYS} == expected
    vectors = real_lattice_vectors(TRICLINIC)
    for key in AXIS_VIEW_KEYS:
        _, up, _ = axis_camera_basis(TRICLINIC, key)
        direction = axis_camera_basis(TRICLINIC, key)[2]
        u = vectors[expected[key]]
        projected = u - (u @ direction) * direction
        assert up == pytest.approx(projected / np.linalg.norm(projected))


def test_a_vertical_close_to_the_view_axis_is_rejected():
    with pytest.raises(ValueError, match="within 30 degrees"):
        axis_tilt_camera(CUBE, "a", 1, "a")
    with pytest.raises(ValueError, match="real lattice vector"):
        axis_tilt_camera(CUBE, "a", 1, "c*")
    flat = np.array([[10.0, 0.0, 0.0], [0.0, 10.0, 0.0], [8.0, 0.0, 5.0]])  # c is 32 deg from a
    assert "c" in admissible_verticals(flat, "a")
    steep = np.array([[10.0, 0.0, 0.0], [0.0, 10.0, 0.0], [9.0, 0.0, 2.0]])
    assert "c" not in admissible_verticals(steep, "a")
    assert default_vertical(steep, "a") == "b"


# --- default selection --------------------------------------------------------


def test_default_scores_the_twelve_axis_senses_as_drawn(tmp_path):
    structure = load(write_cif(tmp_path / "tri.cif", angles=(80, 75, 70)))
    drawn = _drawn(structure)
    matrix = np.asarray(structure.frames[0].bundle.M)
    chosen = axis_tilt.select_default(drawn, matrix)
    assert chosen.selection == "scored"
    assert chosen.candidates_scored == len(axis_tilt.axis_candidates(matrix)) == 12
    assert (chosen.parameters.yaw, chosen.parameters.pitch) == (2.0, 2.0)
    assert chosen.parameters.vertical == default_vertical(matrix, chosen.parameters.axis)
    direction, up = chosen.parameters.camera(matrix)
    assert chosen.direction == pytest.approx(direction)
    again = axis_tilt.select_default(drawn, matrix)
    assert again.parameters == chosen.parameters
    assert again.score.terms() == chosen.score.terms()


def test_default_does_not_depend_on_the_export_size_or_scale(tmp_path):
    structure = load(write_cif(tmp_path / "tri.cif", angles=(80, 75, 70)))
    matrix = np.asarray(structure.frames[0].bundle.M)
    results = []
    for width, height, scale in ((200, 400, 1), (420, 360, 1), (1600, 900, 2)):
        drawn = _drawn(structure, width=width, height=height, scale=scale)
        chosen = axis_tilt.select_default(drawn, matrix)
        results.append((chosen.parameters, chosen.score.terms()))
    assert results[0] == results[1] == results[2]


def test_ties_go_to_the_fixed_candidate_order(monkeypatch):
    matrix = CUBE
    drawn = _cube_scene()
    order = [(a, s) for a, s, _ in axis_tilt.axis_candidates(matrix)]
    assert order == [("c*", 1), ("c*", -1), ("a*", 1), ("a*", -1), ("b*", 1), ("b*", -1)]

    def fake(values):
        calls = iter(values)

        def score_view(*_args, **_kwargs):
            base = next(calls)
            return raster.ViewScore(base, 0.0, 0.0, 1.0, base, 1.0, (0.0, 0.0))

        return score_view

    flat = [0.5] * 6
    monkeypatch.setattr(raster, "score_view", fake(flat))
    assert axis_tilt.select_default(drawn, matrix).parameters.axis == "c*"
    # a* is better than c* by less than the preference margin: c* still wins.
    margin = axis_tilt.PREFERENCE_MARGIN
    monkeypatch.setattr(raster, "score_view", fake([0.5, 0.5, 0.5 - 0.9 * margin, 0.5, 0.5, 0.5]))
    chosen = axis_tilt.select_default(drawn, matrix)
    assert chosen.parameters.axis == "c*"
    assert chosen.best_objective == pytest.approx(0.5 - 0.9 * margin)
    assert chosen.objective == pytest.approx(0.5)
    assert chosen.margin == margin
    # ... by more than the margin: a* wins, and + comes before -.
    monkeypatch.setattr(raster, "score_view", fake([0.5, 0.5, 0.5 - 1.1 * margin, 0.5 - 1.1 * margin, 0.5, 0.5]))
    chosen = axis_tilt.select_default(drawn, matrix)
    assert (chosen.parameters.axis, chosen.parameters.sense) == ("a*", 1)
    monkeypatch.setattr(raster, "score_view", fake([0.5, 0.5, 0.5, 0.5, 0.5, 0.5 - 1.0]))
    chosen = axis_tilt.select_default(drawn, matrix)
    assert (chosen.parameters.axis, chosen.parameters.sense) == ("b*", -1)


def test_preference_margin_rule_on_synthetic_scores():
    prefer = axis_tilt.prefer_in_order
    assert axis_tilt.PREFERENCE_MARGIN == 0.05
    assert prefer([0.30, 0.25, 0.20]) == 1
    assert prefer([0.249, 0.30, 0.20]) == 0
    assert prefer([0.26, 0.25, 0.20]) == 1
    assert prefer([0.251, 0.30, 0.20]) == 2
    assert prefer([0.9, 0.2, 0.2]) == 1
    assert prefer([0.45, 0.4], margin=0.1) == 0


def test_large_scene_skips_scoring_and_uses_the_largest_face(monkeypatch):
    matrix = np.diag([16.784, 51.5853, 54.3902])
    monkeypatch.setattr(raster, "score_view", lambda *a, **k: pytest.fail("scored"))
    chosen = axis_tilt.select_default(_cube_scene(), matrix, large_scene_atoms=0)
    assert chosen.selection == "large_scene"
    assert chosen.score is None
    assert (chosen.parameters.axis, chosen.parameters.sense) == ("a*", 1)
    assert (chosen.parameters.yaw, chosen.parameters.pitch) == (2.0, 2.0)
    assert chosen.parameters.vertical == "c"
    unscored = axis_tilt.select_default(None, matrix)
    assert unscored.selection == "lattice_only"
    assert unscored.parameters == chosen.parameters


def test_score_follows_the_drawn_radii_and_sees_edges():
    drawn = _cube_scene(atoms=((5, 5, 5),), radius=0.5)
    direction, up = axis_tilt_camera(CUBE, "c*", 1, "b")
    axis_view = raster.score_view(drawn, direction, up)
    assert axis_view.h_edge == pytest.approx(2.0 / 3.0, abs=0.05)
    tilted_direction, tilted_up = axis_tilt_camera(CUBE, "c*", 1, "b", 2.0, 2.0)
    tilted = raster.score_view(drawn, tilted_direction, tilted_up)
    assert tilted.h_edge < 0.25 < axis_view.h_edge
    # Two atoms in a column eclipse in an axis view, and not once tilted.
    column = _cube_scene(atoms=((5, 5, 3), (5, 5, 7)), radius=1.0)
    flat_view = raster.score_view(column, direction, up).h_atom
    assert flat_view > 0.4
    assert raster.score_view(column, *axis_tilt_camera(CUBE, "c*", 1, "b", 5.0, 5.0)).h_atom < flat_view - 0.05
    assert raster.score_view(column, *axis_tilt_camera(CUBE, "c*", 1, "b", 20.0, 20.0)).h_atom < 0.05


# --- search -------------------------------------------------------------------


def test_search_evaluates_two_stages_and_prefers_no_tilt_at_a_large_weight(monkeypatch):
    drawn = _cube_scene()
    count = {"n": 0}

    def score_view(*_args, **_kwargs):
        count["n"] += 1
        return raster.ViewScore(0.5, 0.0, 0.0, 1.0, 0.5, 1.0, (0.0, 0.0))

    monkeypatch.setattr(raster, "score_view", score_view)
    chosen = axis_tilt.select_search(drawn, CUBE)
    combos = len(axis_tilt._combinations(CUBE))
    coarse = len(axis_tilt.SEARCH_ANGLES_COARSE) ** 2
    fine = len(axis_tilt.SEARCH_ANGLES_FINE) ** 2
    assert count["n"] == combos * coarse + axis_tilt.SEARCH_REFINED_COMBINATIONS * (fine - coarse)
    assert chosen.candidates_scored == count["n"]
    assert chosen.selection == "search"
    # Equal scores: the smaller tilt wins, then the candidate order.
    assert (chosen.parameters.axis, chosen.parameters.sense) == ("c*", 1)
    assert (chosen.parameters.yaw, chosen.parameters.pitch) == (0.0, 0.0)
    assert 1.0 not in axis_tilt.SEARCH_ANGLES_FINE and 1 not in axis_tilt.SEARCH_ANGLES_COARSE


def test_search_result_is_nameable_deterministic_and_respects_the_tilt_weight(monkeypatch):
    monkeypatch.setattr(axis_tilt, "SEARCH_ANGLES_COARSE", (0.0, 2.0, -2.0))
    monkeypatch.setattr(axis_tilt, "SEARCH_ANGLES_FINE", (0.0, 2.0, -2.0, 3.0))
    drawn = _cube_scene(atoms=((5, 5, 3), (5, 5, 7)), radius=1.0)
    free = axis_tilt.select_search(drawn, CUBE, tilt_weight=0.0)
    again = axis_tilt.select_search(drawn, CUBE, tilt_weight=0.0)
    assert free.parameters == again.parameters
    assert free.parameters.axis in AXIS_VIEW_KEYS and free.parameters.vertical in "abc"
    assert free.parameters.tilt > 0.0, "a column of atoms needs a tilt when tilt is free"
    stiff = axis_tilt.select_search(drawn, CUBE, tilt_weight=50.0)
    assert (stiff.parameters.yaw, stiff.parameters.pitch) == (0.0, 0.0)
    assert free.tilt_weight == 0.0 and stiff.tilt_weight == 50.0
    with pytest.raises(ValueError, match="non-negative"):
        axis_tilt.select_search(drawn, CUBE, tilt_weight=-1.0)


def test_recommend_view_names_the_view_and_validates_strategy_arguments():
    drawn = _cube_scene()
    default = recommend_view(drawn, CUBE)
    assert default.strategy == "axis_tilt" and default.defaults_version == 2
    assert (default.yaw, default.pitch) == (2.0, 2.0)
    assert set(default.terms) == {"hA", "hE", "cE", "fill"}
    assert default.reference_canvas == {"width": 420, "height": 360, "scale": 1.0}
    assert default.to_dict()["candidates_scored"] == default.candidates_scored > 0
    with pytest.raises(ValueError, match="unknown view strategy"):
        recommend_view(drawn, CUBE, strategy="occlusion")
    with pytest.raises(ValueError, match="tilt_weight applies only"):
        recommend_view(drawn, CUBE, tilt_weight=0.2)
    face = recommend_view(drawn, CUBE, strategy="largest_face")
    assert (face.yaw, face.pitch) == (0.0, 0.0) and face.axis == "c*"


# --- molecule without a cell ---------------------------------------------------


def _molecule(points) -> DrawnScene:
    empty = np.empty((0, 3))
    points = np.asarray(points, float)
    return DrawnScene(
        centers=points,
        radii=np.full(len(points), 0.4),
        bond_start=empty,
        bond_end=empty,
        bond_radius=np.empty(0),
        bond_atoms=np.empty((0, 2), dtype=np.int64),
        cell_edges=np.empty((0, 2, 3)),
    )


def test_molecule_looks_along_the_smallest_variance_axis():
    angles = np.linspace(0, 2 * np.pi, 7)[:-1]
    ring = [(3 * math.cos(t), 3 * math.sin(t), 0.1 * (-1) ** k) for k, t in enumerate(angles)]
    ring += [(7.0, 0.5, 0.0), (7.5, -0.4, 0.05)]
    view = recommend_view(_molecule(ring), None, has_cell=False)
    assert view.strategy == "molecule" and view.selection == "molecule"
    assert abs(view.direction[2]) == pytest.approx(1.0, abs=1e-3)
    assert abs(view.up[2]) < 1e-3
    again = recommend_view(_molecule(ring), None, has_cell=False)
    assert again.direction == view.direction and again.up == view.up


def test_molecule_with_a_degenerate_face_axis_is_still_deterministic():
    # S4-symmetric: the two smallest variances are equal.
    s4 = [(1, 1, 1), (-1, -1, 1), (-1, 1, -1), (1, -1, -1), (0, 0, 2.5), (0, 0, -2.5)]
    first = recommend_view(_molecule(s4), None, has_cell=False)
    second = recommend_view(_molecule(s4), None, has_cell=False)
    assert first.direction == second.direction
    assert np.linalg.norm(first.direction) == pytest.approx(1.0)


# --- removed heuristics --------------------------------------------------------


def test_chemistry_view_heuristics_are_gone():
    import importlib

    import mat_viewer.viewpoint as viewpoint
    from mat_viewer.loader import core as loader_core
    from mat_viewer.presets import core as presets_core

    for name in ("VIEW_SCORE_WEIGHTS", "VIEW_GROUP_SELECTORS", "auto_view_dir",
                 "register_view_score_weights", "list_view_score_weights",
                 "search_view_direction", "clear_view_cache", "ENTRY_DEFAULT_STRATEGIES"):
        assert not hasattr(viewpoint, name), name
    for module in ("core", "scale", "search_cache"):
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module(f"mat_viewer.viewpoint.{module}")
    assert not hasattr(presets_core, "DEFAULT_STRUCTURE_PRESETS")
    assert not hasattr(loader_core, "_UPLOAD_DEFAULT_VIEW_DIR")
    assert presets_core.default_preset()["structures"] == {}
    banned = ("_classify_clusters", "VIEW_SCORE_WEIGHTS", "_UPLOAD_DEFAULT_VIEW_DIR",
              "DEFAULT_STRUCTURE_PRESETS", "legacy_elements", "view_weights", "view-weights")
    for path in (ROOT / "mat_viewer").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for token in banned:
            assert token not in text, (path, token)
    camera_code = [
        *sorted((ROOT / "mat_viewer" / "viewpoint").glob("*.py")),
        ROOT / "mat_viewer" / "loader" / "initial_view.py",
        ROOT / "mat_viewer" / "render" / "cli_viewpoint.py",
        ROOT / "mat_viewer" / "render" / "cli_camera.py",
        ROOT / "mat_viewer" / "math" / "rotation.py",
        ROOT / "mat_viewer" / "math" / "camera.py",
    ]
    for token in ("MPEP", "HPEP", "DAP-4", "compound_name"):
        for path in camera_code:
            assert token not in path.read_text(encoding="utf-8"), (path, token)


def test_viewpoint_code_reads_no_element_or_compound_names():
    import re

    pattern = re.compile(r"\b(elem|element|elements|symbol|cov_r|atom_r|compound)\b")
    for path in sorted((ROOT / "mat_viewer" / "viewpoint").glob("*.py")):
        code = "\n".join(
            line for line in path.read_text(encoding="utf-8").splitlines()
            if not line.lstrip().startswith("#")
        )
        assert not pattern.search(code.replace('"""', "")), path
