"""CLI contract and shared entry points of the default view."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from mat_viewer.cli import main
from mat_viewer.viewpoint import axis_tilt

ROOT = Path(__file__).resolve().parents[2]
TRICLINIC = ROOT / "tests/fixtures/structures/synthetic_triclinic.cif"
MOF = ROOT / "examples/periodic_bond_fade/mof_pcu_framework.cif"


def _render(tmp_path, capsys, *extra, source=TRICLINIC, width=240, height=200):
    out = tmp_path / "view.png"
    code = main(
        ["render", str(source), "-o", str(out), "--backend", "cpu",
         "--width", str(width), "--height", str(height), "--json", *extra]
    )
    assert code in (None, 0)
    return json.loads(capsys.readouterr().out)


def _viewpoint(payload):
    return payload["camera_fit"]["viewpoint"]


def test_default_reports_the_named_view(tmp_path, capsys) -> None:
    view = _viewpoint(_render(tmp_path, capsys))
    assert view["strategy"] == "axis_tilt"
    assert view["axis"] in axis_tilt.AXIS_ORDER and view["sense"] in {"+", "-"}
    assert view["vertical"] in {"b", "c"}
    assert (view["yaw"], view["pitch"]) == (2.0, 2.0)
    assert set(view["terms"]) == {"hA", "hE", "cE", "fill"}
    assert view["reference_canvas"] == {"width": 420, "height": 360, "scale": 1.0}
    assert view["defaults_version"] == 2
    assert view["candidates_scored"] == 12


def test_default_view_ignores_output_size_and_scale(tmp_path, capsys) -> None:
    small = _viewpoint(_render(tmp_path, capsys, width=200, height=300))
    large = _viewpoint(_render(tmp_path, capsys, "--scale", "2", width=640, height=360))
    keys = ("axis", "sense", "vertical", "yaw", "pitch", "terms")
    assert {k: small[k] for k in keys} == {k: large[k] for k in keys}


def test_camera_axis_alone_is_the_exact_axis(tmp_path, capsys) -> None:
    payload = _render(tmp_path, capsys, "--camera-axis", "c*")
    view = _viewpoint(payload)
    assert (view["axis"], view["sense"], view["yaw"], view["pitch"]) == ("c*", "+", 0.0, 0.0)
    assert view["vertical"] == "b"
    assert view["strategy"] == "explicit"
    matrix = _cell_matrix(TRICLINIC)
    normal = np.cross(matrix[0], matrix[1])
    direction = np.asarray(view["direction"])
    assert abs(direction @ normal / np.linalg.norm(normal)) == pytest.approx(1.0, abs=1e-9)


def _cell_matrix(path):
    from mat_viewer.agent import load_structure

    return np.asarray(load_structure(str(path)).frames[0].bundle.M, dtype=float)


def test_yaw_pitch_vertical_flags_combine_with_the_axis(tmp_path, capsys) -> None:
    view = _viewpoint(
        _render(tmp_path, capsys, "--camera-axis=-a*", "--yaw", "3", "--pitch", "1", "--vertical", "b")
    )
    assert (view["axis"], view["sense"], view["vertical"]) == ("a*", "-", "b")
    assert (view["yaw"], view["pitch"]) == (3.0, 1.0)
    matrix = _cell_matrix(TRICLINIC)
    up = np.asarray(view["up"])
    right = np.cross(up, np.asarray(view["direction"]))
    assert abs(matrix[1] @ right) < 1e-8 * np.linalg.norm(matrix[1])


def test_inadmissible_vertical_is_an_error(tmp_path, capsys) -> None:
    with pytest.raises(SystemExit) as error:
        _render(tmp_path, capsys, "--camera-axis", "a", "--vertical", "a")
    assert error.value.code != 0
    assert "vertical" in capsys.readouterr().err


def test_tilt_flags_need_an_axis(tmp_path, capsys) -> None:
    with pytest.raises(SystemExit):
        _render(tmp_path, capsys, "--yaw", "3")
    assert "--camera-axis" in capsys.readouterr().err


def test_search_is_opt_in_and_reports_its_cost(tmp_path, capsys, monkeypatch) -> None:
    monkeypatch.setattr(axis_tilt, "SEARCH_ANGLES_COARSE", (0.0, 2.0))
    monkeypatch.setattr(axis_tilt, "SEARCH_ANGLES_FINE", (0.0, 2.0, -2.0))
    monkeypatch.setattr(axis_tilt, "SEARCH_REFINED_COMBINATIONS", 1)
    view = _viewpoint(_render(tmp_path, capsys, "--view-strategy", "axis_search"))
    assert view["strategy"] == "axis_search"
    assert view["tilt_weight"] == pytest.approx(axis_tilt.DEFAULT_TILT_WEIGHT)
    assert view["candidates_scored"] > 12
    assert view["vertical"] in {"a", "b", "c"}
    assert abs(view["yaw"]) <= 2.0 and abs(view["pitch"]) <= 2.0


def test_fade_stubs_and_cell_box_stay_inside_a_tilted_frame() -> None:
    from argparse import Namespace

    from _viewpoint_helpers import load
    from mat_viewer.cli import _camera_spec
    from mat_viewer.render.cli_camera import _drawn_plan
    from mat_viewer.viewpoint.drawn import screen_basis

    structure = load(MOF)
    args = Namespace(
        output="figure.png", width=420, height=360, show_hydrogen=True,
        show_unit_cell=True, camera_axis=None, view_direction=None,
        camera_position=None, camera_up=None, camera_distance=1.8,
        projection="orthographic", style="ball_stick", atom_scale=1.0,
        bond_radius=0.15, min_atom_radius=None, include_boundary_replicas=None,
        ortho_scale=None, field_of_view=None, camera_target=None, camera_clip=None,
    )
    camera = _camera_spec(structure, args, display="unit_cell")
    drawn = _drawn_plan(structure, args, "unit_cell", None, None)
    assert len(drawn.bond_start) > 0 and len(drawn.cell_edges) == 12
    direction = np.asarray(camera.position) - np.asarray(camera.target)
    right, up, _ = screen_basis(direction, np.asarray(camera.up, dtype=float))
    x0, x1, y0, y1 = drawn.support(right, up)
    target = np.asarray(camera.target)
    tx, ty = target @ right, target @ up
    aspect = args.width / args.height
    assert tx - camera.ortho_scale * aspect <= x0 and x1 <= tx + camera.ortho_scale * aspect
    assert ty - camera.ortho_scale <= y0 and y1 <= ty + camera.ortho_scale
    # a tilted view really: the direction is not parallel to a cartesian axis
    assert np.max(np.abs(direction / np.linalg.norm(direction))) < 1.0 - 1e-4


def test_lattice_camera_default_and_exact_axis() -> None:
    from mat_viewer.viewpoint import lattice_camera

    matrix = _cell_matrix(TRICLINIC)
    direction, up = lattice_camera(matrix)
    exact, exact_up = lattice_camera(matrix, "b")
    assert direction @ exact < 1.0
    assert np.degrees(np.arccos(direction @ exact)) < 180.0
    assert exact == pytest.approx(matrix[1] / np.linalg.norm(matrix[1]), abs=1e-9) or exact == pytest.approx(
        -matrix[1] / np.linalg.norm(matrix[1]), abs=1e-9
    )
    assert abs(exact @ exact_up) < 1e-9


def test_initial_view_uses_the_shared_function_and_presets_win() -> None:
    from mat_viewer.loader.initial_view import resolve_initial_view

    matrix = _cell_matrix(TRICLINIC)
    shared = resolve_initial_view(name="x", source="serve", M=matrix, preset=None)
    assert shared.strategy == "axis_tilt"
    assert (shared.yaw, shared.pitch) == (2.0, 2.0)
    preset = {"structures": {"x": {"view_direction": [0.0, 0.0, 1.0], "up": [0.0, 1.0, 0.0]}}}
    chosen = resolve_initial_view(name="x", source="catalog", M=matrix, preset=preset)
    assert chosen.strategy == "preset"
    assert tuple(chosen.direction) == pytest.approx((0.0, 0.0, 1.0))


def test_tui_axis_keys_are_exact_lattice_axes() -> None:
    from mat_viewer.math.camera import Camera
    from mat_viewer.tui.loader_adapter import load_for_tui

    crystal = load_for_tui(str(TRICLINIC))
    matrix = np.asarray(crystal.lattice.matrix, dtype=float)
    for name, vector in zip("abc", matrix):
        camera = Camera.from_view_name(name, crystal)
        view = np.asarray(camera.view_direction)
        view = view / np.linalg.norm(view)
        assert abs(abs(view @ vector) / np.linalg.norm(vector) - 1.0) < 1e-9
    assert Camera.from_view_name("auto", crystal) is not None


def test_projection_defaults_to_orthographic() -> None:
    from mat_viewer.config.schema import BUILTIN_STYLE
    from mat_viewer.presets.core import default_preset

    assert BUILTIN_STYLE["projection"] == "orthographic"
    assert default_preset()["structures"] == {}


def test_negative_camera_axis_works_with_a_space_and_with_equals(tmp_path, capsys) -> None:
    spaced = _viewpoint(_render(tmp_path, capsys, "--camera-axis", "-c*"))
    joined = _viewpoint(_render(tmp_path, capsys, "--camera-axis=-c*"))
    assert (spaced["axis"], spaced["sense"]) == ("c*", "-")
    assert spaced["direction"] == joined["direction"]
    other = _viewpoint(_render(tmp_path, capsys, "--camera-axis", "-b", "--yaw", "3"))
    assert (other["axis"], other["sense"], other["yaw"]) == ("b", "-", 3.0)


def test_join_negative_camera_axis_touches_only_that_token() -> None:
    from mat_viewer.cli import join_negative_camera_axis

    argv = ["render", "x.cif", "--camera-axis", "-a*", "-o", "-b", "--camera-axis", "c"]
    assert join_negative_camera_axis(argv) == [
        "render", "x.cif", "--camera-axis=-a*", "-o", "-b", "--camera-axis", "c",
    ]


DISPLAY_CONSISTENT_FIXTURES = {
    "urea": "examples/molecule_focus/urea_1008775.cif",
    "petn": "docs/images/showcase_petn_h.cif",
    "triclinic": "tests/fixtures/structures/synthetic_triclinic.cif",
    "nacl": "tests/fixtures/structures/synthetic_nacl.cif",
    "caffeine": "docs/images/showcase_caffeine_pair.cif",
}

ENTRY_FIXTURES = {
    **DISPLAY_CONSISTENT_FIXTURES,
    "lowsym": "benchmarks/structures/low_symmetry.cif",
}

# The caffeine fixture carries refined disorder; MolCrysKit warns about it.
DISORDER_WARNING = pytest.mark.filterwarnings(
    "ignore:Structure contains disorder:UserWarning"
)


def _default_view(path, display):
    from argparse import Namespace

    from _viewpoint_helpers import load
    from mat_viewer.render.cli_camera import _drawn_plan

    structure = load(ROOT / path)
    args = Namespace(
        show_hydrogen=True, style="ball_stick", atom_scale=1.0, bond_radius=0.15,
        min_atom_radius=None, include_boundary_replicas=None, show_unit_cell=True,
        output="x.png", width=420, height=360, camera_axis=None, view_direction=None,
    )
    drawn = _drawn_plan(structure, args, display, None, None)
    matrix = np.asarray(structure.frames[0].bundle.M, dtype=float)
    return axis_tilt.select_default(drawn, matrix)


@DISORDER_WARNING
@pytest.mark.parametrize("name", sorted(DISPLAY_CONSISTENT_FIXTURES))
def test_axis_and_sense_agree_between_unit_cell_and_formula_unit(name) -> None:
    path = DISPLAY_CONSISTENT_FIXTURES[name]
    cell = _default_view(path, "unit_cell")
    unit = _default_view(path, "formula_unit")
    assert (cell.parameters.axis, cell.parameters.sense) == (
        unit.parameters.axis,
        unit.parameters.sense,
    )
    assert cell.margin == axis_tilt.PREFERENCE_MARGIN
    assert cell.best_objective <= cell.objective <= cell.best_objective + cell.margin


@DISORDER_WARNING
@pytest.mark.parametrize("name", sorted(ENTRY_FIXTURES))
def test_serve_and_tui_initial_cameras_equal_the_render_default(name, tmp_path, capsys) -> None:
    import os

    from mat_viewer.loader.core import build_loaded_crystal
    from mat_viewer.math.camera import Camera
    from mat_viewer.tui.loader_adapter import load_for_tui

    path = str(ROOT / ENTRY_FIXTURES[name])
    render = _viewpoint(_render(tmp_path, capsys, source=path))
    direction, up = np.asarray(render["direction"]), np.asarray(render["up"])

    bundle = build_loaded_crystal(name=name, cif_path=os.path.abspath(path))
    assert np.allclose(bundle.view_direction, direction, atol=1e-9, rtol=0)
    assert np.allclose(bundle.up, up, atol=1e-9, rtol=0)
    assert bundle.scene["_view_recommendation"]["selection"] == "scored"

    camera = Camera.from_view_name("auto", load_for_tui(path))
    assert np.allclose(camera.view_direction, direction, atol=1e-9, rtol=0)
    basis = np.asarray(camera.basis, dtype=float)
    assert np.allclose(basis[1], up, atol=1e-9, rtol=0)


def test_json_reports_the_margin_and_both_scores(tmp_path, capsys) -> None:
    view = _viewpoint(_render(tmp_path, capsys))
    assert view["preference_margin"] == axis_tilt.PREFERENCE_MARGIN
    assert view["best_score"] <= view["score"] <= view["best_score"] + view["preference_margin"]


def test_tui_default_camera_reports_zero_roll_not_360() -> None:
    from mat_viewer.math.camera import Camera
    from mat_viewer.tui.loader_adapter import load_for_tui

    for name in ("auto", "a", "b", "c"):
        camera = Camera.from_view_name(name, load_for_tui(str(ROOT / "docs/qa/urea-default.cif")))
        assert 0.0 <= camera.roll < 360.0
        assert 0.0 <= camera.azimuth < 360.0


def test_degenerate_cell_takes_the_large_scene_path_not_a_slow_raster(tmp_path) -> None:
    """Two atoms in a 0.25 A cell draw thousands of long fade stubs."""
    from mat_viewer.loader.core import build_loaded_crystal

    cif = tmp_path / "tiny.cif"
    cif.write_text(
        "\n".join(
            [
                "data_tiny",
                "_cell_length_a 0.25",
                "_cell_length_b 0.25",
                "_cell_length_c 0.25",
                "_cell_angle_alpha 90",
                "_cell_angle_beta 90",
                "_cell_angle_gamma 90",
                "_space_group_name_H-M_alt 'P 1'",
                "loop_",
                "_space_group_symop_operation_xyz",
                "'x, y, z'",
                "loop_",
                "_atom_site_label",
                "_atom_site_type_symbol",
                "_atom_site_fract_x",
                "_atom_site_fract_y",
                "_atom_site_fract_z",
                "_atom_site_occupancy",
                "C1 C 0.02 0.04 0.08 1",
                "O1 O 0.70 0.80 0.90 1",
                "",
            ]
        )
    )
    bundle = build_loaded_crystal(name="tiny", cif_path=str(cif))
    assert bundle.scene["_view_recommendation"]["selection"] == "large_scene"
