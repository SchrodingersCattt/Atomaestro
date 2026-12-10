"""Every initial-view entry calls one recommendation function (#330).

Catalog, upload and ``serve --cif`` loads, the ``mat-vis render`` default
camera and the ``recommend`` camera action all go through
``mat_viewer.viewpoint.recommend.recommend_view``. For one explicit
strategy they return the same direction.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pytest

from mat_viewer.viewpoint import clear_view_cache
from mat_viewer.viewpoint import recommend as viewpoint_recommend

ROOT = Path(__file__).resolve().parents[1]
_TOLERANCE = 1e-9
_SPREAD_CIF = """data_spread
_cell_length_a 12
_cell_length_b 12
_cell_length_c 12
_cell_angle_alpha 90
_cell_angle_beta 90
_cell_angle_gamma 90
_space_group_name_H-M_alt 'P 1'
loop_
_space_group_symop_operation_xyz
'x, y, z'
loop_
_atom_site_label
_atom_site_type_symbol
_atom_site_fract_x
_atom_site_fract_y
_atom_site_fract_z
_atom_site_occupancy
C1 C 0.20 0.20 0.20 1
C2 C 0.40 0.22 0.25 1
C3 C 0.28 0.45 0.30 1
O1 O 0.55 0.40 0.48 1
"""


@pytest.fixture
def spread_cif(tmp_path: Path) -> Path:
    path = tmp_path / "spread.cif"
    path.write_text(_SPREAD_CIF, encoding="utf-8")
    clear_view_cache()
    return path


@pytest.fixture
def recorded(monkeypatch):
    calls: list[tuple[str | None, object]] = []
    real = viewpoint_recommend.recommend_view

    def spy(*args, **kwargs):
        result = real(*args, **kwargs)
        calls.append((kwargs.get("entry"), result))
        return result

    monkeypatch.setattr(viewpoint_recommend, "recommend_view", spy)
    return calls


def _unit(vector) -> np.ndarray:
    array = np.asarray(vector, dtype=float)
    return array / np.linalg.norm(array)


def _render_parser():
    from mat_viewer.cli import _build_render_parser

    parser = argparse.ArgumentParser()
    return _build_render_parser(parser.add_subparsers())


def test_catalog_upload_and_serve_cif_share_one_recommendation(spread_cif, recorded):
    from mat_viewer.loader import build_loaded_crystal

    bundles = {
        source: build_loaded_crystal(
            name="spread", cif_path=str(spread_cif), title="spread", source=source
        )
        for source in ("catalog", "upload", "cli")
    }

    assert [entry for entry, _ in recorded] == ["catalog", "upload", "cli"]
    reference = np.asarray(bundles["catalog"].view_direction, dtype=float)
    for source, bundle in bundles.items():
        diagnostics = bundle.scene["_view_recommendation"]
        assert diagnostics["strategy"] == "occlusion", source
        assert diagnostics["entry"] == source
        np.testing.assert_allclose(bundle.view_direction, reference, atol=_TOLERANCE)


def test_preset_and_fixed_strategy_still_win(spread_cif, recorded):
    from mat_viewer.loader import build_loaded_crystal

    fixed = build_loaded_crystal(
        name="spread",
        cif_path=str(spread_cif),
        title="spread",
        source="upload",
        view_strategy="fixed",
    )
    np.testing.assert_allclose(fixed.view_direction, np.ones(3) / np.sqrt(3.0))
    assert fixed.scene["_view_recommendation"]["strategy"] == "fixed"

    preset = {"structures": {"spread": {"view_direction": [1.0, 0.0, 0.0]}}}
    for source in ("catalog", "upload"):
        pinned = build_loaded_crystal(
            name="spread",
            cif_path=str(spread_cif),
            title="spread",
            source=source,
            preset=preset,
        )
        assert pinned.view_direction == pytest.approx([1.0, 0.0, 0.0])
        assert pinned.scene["_view_recommendation"]["strategy"] == "preset"


def test_render_default_stays_largest_face_and_strategy_agrees(spread_cif, recorded):
    from mat_viewer.agent import load_structure
    from mat_viewer.cli import _camera_spec
    from mat_viewer.loader import build_loaded_crystal
    from mat_viewer.render.cli_controls import _camera_request, _validate_render_options

    render = _render_parser()
    structure = load_structure(spread_cif)
    load_entry, load_result = recorded[-1]
    assert load_entry == "upload" and load_result.strategy == "fixed"

    default_args = render.parse_args([str(spread_cif), "-o", "figure.png"])
    _validate_render_options(default_args)
    camera = _camera_spec(structure, default_args, display="unit_cell")
    entry, result = recorded[-1]
    assert entry == "render" and result.strategy == "largest_face"
    eye = np.asarray(camera.position) - np.asarray(camera.target)
    np.testing.assert_allclose(_unit(eye), result.direction, atol=_TOLERANCE)
    assert default_args.camera_fit_record["viewpoint"]["strategy"] == "largest_face"
    assert _camera_request(default_args)["axis"] == "auto_largest_face"

    occlusion_args = render.parse_args(
        [str(spread_cif), "-o", "figure.png", "--view-strategy", "occlusion"]
    )
    _validate_render_options(occlusion_args)
    assert occlusion_args.renderer == "general"
    assert _camera_request(occlusion_args)["view_strategy"] == "occlusion"
    camera = _camera_spec(structure, occlusion_args, display="unit_cell")
    entry, result = recorded[-1]
    assert entry == "render" and result.strategy == "occlusion"
    viewpoint = occlusion_args.camera_fit_record["viewpoint"]
    assert viewpoint["scale_policy"] == "dense_pairs"
    assert viewpoint["terms"] and viewpoint["reference"]["strategy"] == "largest_face"

    catalog = build_loaded_crystal(
        name="spread", cif_path=str(spread_cif), title="spread", source="catalog"
    )
    eye = np.asarray(camera.position) - np.asarray(camera.target)
    np.testing.assert_allclose(_unit(eye), catalog.view_direction, atol=_TOLERANCE)


def test_render_view_flags_reach_the_scorer_or_fail_clearly(spread_cif):
    from mat_viewer.render.cli_controls import _camera_request, _validate_render_options

    render = _render_parser()
    base = [str(spread_cif), "-o", "figure.png"]
    for extra, message in (
        (["--view-weights", '{"occlusion": 2.0}'], "--view-strategy occlusion"),
        (
            ["--view-strategy", "largest_face", "--view-weights", '{"occlusion": 2}'],
            "--view-strategy occlusion",
        ),
        (["--view-strategy", "occlusion", "--view-weights", '{"nope": 1}'], "unknown keys"),
        (["--view-strategy", "occlusion", "--view-weights", "[1]"], "JSON object"),
        (["--view-strategy", "occlusion", "--camera-axis", "c"], "cannot be combined"),
        (["--view-strategy", "occlusion", "--renderer", "batch"], "general renderer"),
    ):
        with pytest.raises(ValueError, match=message):
            _validate_render_options(render.parse_args(base + extra))

    accepted = render.parse_args(
        base + ["--view-strategy", "auto", "--view-weights", '{"occlusion": 2.0}']
    )
    _validate_render_options(accepted)
    request = _camera_request(accepted)
    assert request["view_strategy"] == "auto"
    assert request["view_weights"] == {"occlusion": 2.0}
    assert request["axis"] == "auto"


def test_recommend_action_agrees_and_reset_stays_distinct(tmp_path, spread_cif, recorded):
    from mat_viewer.app import ViewerBackend
    from mat_viewer.loader import build_loaded_crystal
    from mat_viewer.presets import default_preset_path

    backend = ViewerBackend(
        preset_path=default_preset_path(), names=[], root_dir=str(tmp_path)
    )
    try:
        bundle = build_loaded_crystal(
            name="spread", cif_path=str(spread_cif), title="spread", source="catalog"
        )
        backend.bundles[bundle.name] = bundle
        backend.structure_names.append(bundle.name)
        scene_id = str(backend.create_scene(structure=bundle.name, label=bundle.name)["id"])

        reset_before = backend.camera_action("reset", scene_id=scene_id, broadcast=False)
        calls_before = len(recorded)
        camera = backend.camera_action(
            "recommend", scene_id=scene_id, broadcast=False, strategy="occlusion"
        )
        assert len(recorded) == calls_before + 1
        assert recorded[-1][0] == "recommend"
        eye = np.array([camera["eye"][axis] for axis in "xyz"], dtype=float)
        center = np.array([camera["center"][axis] for axis in "xyz"], dtype=float)
        np.testing.assert_allclose(
            _unit(eye - center), bundle.view_direction, atol=_TOLERANCE
        )
        diagnostics = backend.view_recommendation(scene_id)
        assert diagnostics["strategy"] == "occlusion"
        assert diagnostics["entry"] == "recommend"

        calls_before = len(recorded)
        reset_after = backend.camera_action("reset", scene_id=scene_id, broadcast=False)
        assert len(recorded) == calls_before
        assert reset_after["eye"] == reset_before["eye"]
    finally:
        backend.close()


def test_canvas_toolbar_has_a_distinct_recommend_control():
    from mat_viewer.app.camera_helpers import recommend_tool_button

    button = recommend_tool_button()
    assert button.id == "canvas-view-recommend"
    assert button.children == "Recommend"
    script = (ROOT / "frontend" / "assets" / "mattervis.js").read_text(encoding="utf-8")
    assert "#canvas-view-recommend" in script
    assert '"canvas-view-recommend" ? "recommend"' in script
    factory = (ROOT / "mat_viewer" / "app" / "factory.py").read_text(encoding="utf-8")
    assert "recommend_tool_button()" in factory
    assert 'id="canvas-view-reset"' in factory
