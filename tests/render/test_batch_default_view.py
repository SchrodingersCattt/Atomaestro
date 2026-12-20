"""The default view is one function of the drawn content in both renderers."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from mat_viewer.cli import main
from mat_viewer.render.cpu.batch import NUMBA_AVAILABLE
from mat_viewer.viewpoint import axis_tilt

ROOT = Path(__file__).resolve().parents[2]
SMALL = ROOT / "tests/fixtures/structures/synthetic_triclinic.cif"
UREA = ROOT / "examples/molecule_focus/urea_1008775.cif"

needs_numba = pytest.mark.skipif(not NUMBA_AVAILABLE, reason="batch renderer requires numba")


def _general(tmp_path, capsys, source, *extra):
    out = tmp_path / "general.png"
    main(["render", str(source), "-o", str(out), "--renderer", "general", "--backend", "cpu",
          "--width", "200", "--height", "160", "--json", *extra])
    view = json.loads(capsys.readouterr().out)["camera_fit"]["viewpoint"]
    return np.asarray(view["direction"]), np.asarray(view["up"]), view


def _batch(tmp_path, capsys, source, *extra, output="batch.png"):
    out = tmp_path / output
    profile = tmp_path / "profile.json"
    main(["render", str(source), "-o", str(out), "--renderer", "batch", "--width", "200",
          "--height", "160", "--profile-json", str(profile), *extra])
    capsys.readouterr()
    camera = json.loads(profile.read_text())["camera"]
    direction = np.asarray(camera["position"]) - np.asarray(camera["target"])
    return direction / np.linalg.norm(direction), np.asarray(camera["up"]), out


def _workload(source, repeat=(1, 1, 1)):
    from argparse import Namespace

    from mat_viewer.render.fast_cli import inspect_workload

    args = Namespace(input=str(source), input_format=None, type_map=None, repeat=repeat,
                     frame=0, frame_range=None, stride=None, frames=None)
    return args, inspect_workload(args)


def test_batch_default_view_equals_the_general_default_without_numba(tmp_path, capsys) -> None:
    """The selection helper itself needs no numba."""
    from argparse import Namespace

    from mat_viewer.render.fast_cli import batch_default_view

    for source in (SMALL, UREA):
        direction, up, _ = _general(tmp_path, capsys, source)
        args = Namespace(
            input=str(source), input_format=None, type_map=None, repeat=(1, 1, 1),
            camera_axis=None, view_direction=None, camera_position=None, view="auto",
            width=200, height=160, show_hydrogen=True, style="ball_stick", atom_scale=1.0,
            bond_radius=0.15, min_atom_radius=None, include_boundary_replicas=None,
            show_unit_cell=None, view_strategy=None, view_tilt_weight=None,
        )
        workload = Namespace(frame_indices=(0,), atom_frames=1)
        chosen = batch_default_view(args, workload)
        assert np.allclose(chosen[0], direction, atol=1e-9, rtol=0)
        assert np.allclose(chosen[1], up, atol=1e-9, rtol=0)


def test_batch_default_view_skips_the_plan_above_the_threshold() -> None:
    from argparse import Namespace

    from mat_viewer.render.fast_cli import batch_default_view

    args = Namespace(camera_axis=None, view_direction=None, camera_position=None)
    huge = Namespace(frame_indices=(0,), atom_frames=axis_tilt.LARGE_SCENE_ATOMS + 1)
    args.repeat = (1, 1, 1)
    assert batch_default_view(args, huge) is None
    explicit = Namespace(camera_axis="c", view_direction=None, camera_position=None)
    assert batch_default_view(explicit, huge) is None


@needs_numba
@pytest.mark.parametrize("source", [SMALL, UREA], ids=["triclinic", "urea"])
def test_batch_png_camera_equals_the_general_default(tmp_path, capsys, source) -> None:
    direction, up, _ = _general(tmp_path, capsys, source)
    got_direction, got_up, _ = _batch(tmp_path, capsys, source)
    assert np.allclose(got_direction, direction, atol=1e-9, rtol=0)
    # the batch camera stores the orthonormalised up of the screen
    assert abs(float(np.dot(got_up / np.linalg.norm(got_up), up / np.linalg.norm(up)))) > 1 - 1e-9


@needs_numba
def test_batch_above_the_threshold_uses_the_large_scene_path(tmp_path, capsys, monkeypatch) -> None:
    # The triclinic fixture draws 2 atoms; the threshold is read at call time.
    monkeypatch.setattr(axis_tilt, "LARGE_SCENE_ATOMS", 1)
    direction, up, view = _general(tmp_path, capsys, SMALL)
    assert view["selection"] == "large_scene"
    got_direction, got_up, _ = _batch(tmp_path, capsys, SMALL)
    assert np.allclose(got_direction, direction, atol=1e-9, rtol=0)
    assert abs(float(np.dot(got_up / np.linalg.norm(got_up), up / np.linalg.norm(up)))) > 1 - 1e-9


@needs_numba
def test_batch_gif_uses_one_camera_for_every_frame(tmp_path, capsys) -> None:
    frames = []
    for shift in (0.0, 0.3, 0.6):
        frames.append(
            "3\n"
            'Lattice="6 0 0 0 7 0 0 0 8" Properties=species:S:1:pos:R:3 pbc="T T T"\n'
            f"O 1.0 1.0 {1.0 + shift}\nH 1.9 1.0 1.0\nH 0.5 1.8 1.2\n"
        )
    source = tmp_path / "frames.extxyz"
    source.write_text("".join(frames), encoding="utf-8")
    direction, up, _ = _general(tmp_path, capsys, source)
    got_direction, _got_up, out = _batch(tmp_path, capsys, source, "--frame-range", "0:3", output="movie.gif")
    assert np.allclose(got_direction, direction, atol=1e-9, rtol=0)
    with Image.open(out) as image:
        assert image.n_frames == 3
    profile = json.loads((tmp_path / "profile.json").read_text())
    assert profile["shared_viewport"] is True
    assert profile["selected_frames"] == [0, 1, 2]
