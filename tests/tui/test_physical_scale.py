"""Physical terminal scale across projection, interaction and agent sessions."""
import asyncio

import numpy as np
import pytest

from mat_viewer.math.camera import Camera
from mat_viewer.tui.controller import TerminalViewController
from mat_viewer.tui.crystal_ir import AtomIR, CrystalIR, Lattice
from mat_viewer.tui.session import TerminalAction, TerminalSession


def scene(radius):
    # Azimuth and elevation zero project Y to screen right and Z to screen up.
    points = [(0, 0, 0), (0, 2, 0), (0, 0, 2), (0, radius, radius)]
    return CrystalIR(
        lattice=Lattice(10, 10, 10, 90, 90, 90, np.eye(3) * 10),
        atoms=[AtomIR("C", np.array(point, dtype=float), np.array(point) / 10,
                      label=f"C{i}", index=i, atom_id=f"site:{i}", display_copy_id=f"copy:{i}")
               for i, point in enumerate(points)],
    )


@pytest.mark.parametrize("radius", [4, 100, 1000])
@pytest.mark.parametrize("axes", [False, True])
def test_absolute_scale_tracks_cells_and_hit_map(radius, axes):
    camera = Camera(azimuth=0, elevation=0, distance=radius, target=np.zeros(3))
    ctrl = TerminalViewController(scene(radius), camera=camera, columns_per_angstrom=6,
                                  show_axes=axes, show_bonds=False, show_cell=False,
                                  show_depth=False, label_mode="element", mono=True)
    for width, height in [(101, 37), (81, 25)]:
        frame = ctrl.resize_viewport(width, height).frame.splitlines()
        hits = ctrl.atom_hit_map()
        a, b, c = hits[:3]
        assert b.col - a.col == pytest.approx(12, abs=1)
        assert a.row - c.row == pytest.approx(6, abs=1)
        assert all(frame[hit.row][hit.col] == "C" for hit in hits)
        assert ctrl.state.viewport.scale == pytest.approx(6 * radius)
    ctrl.zoom(factor=2)
    ctrl.orbit(yaw_deg=45)
    ctrl.pan(dx=0.01)
    ctrl.set_display(show_hydrogen=False)
    assert ctrl.state.viewport.scale == pytest.approx(12 * radius)
    saved = ctrl.save_view("local")
    assert ctrl.list_views()[0].state.viewport == saved.state.viewport
    local = ctrl.observe().frame
    ctrl.toggle_scale()
    assert ctrl.columns_per_angstrom is None
    assert ctrl.toggle_scale().frame == local
    ctrl.fit()
    assert ctrl.columns_per_angstrom is None
    assert ctrl.restore_view("local").frame == local
    ctrl.reset_view()
    assert ctrl.columns_per_angstrom == 6


def test_static_and_session_physical_frames_agree():
    from argparse import ArgumentParser
    from mat_viewer.cli import _build_tui_parser
    from mat_viewer.math.camera import project_points
    from mat_viewer.tui.cli import compose_static_frame

    parser = ArgumentParser()
    _build_tui_parser(parser.add_subparsers())
    args = parser.parse_args(["tui", "scene.cif", "--columns-per-angstrom", "6",
                              "--charset", "ascii7", "--width", "80", "--height", "24"])
    crystal = scene(100)
    camera = Camera.from_view_name("diagonal", crystal)
    points, depth = project_points(camera, crystal.cart_coords)
    picture = compose_static_frame(args, crystal, camera, points, depth, label_mode="element")
    session = TerminalSession(crystal, camera=camera, label_mode="element", width=80,
                              height=24, columns_per_angstrom=6, charset="ascii7")
    try:
        assert picture.splitlines() == [line.rstrip() for line in session.observe().screen_lines]
    finally:
        session.close()


def test_session_scale_focus_and_reset():
    session = TerminalSession(scene(50), columns_per_angstrom=5, charset="ascii7")
    try:
        initial = session.observe()
        session.execute(TerminalAction("focus", {"atom_id": "site:3"}))
        assert any(h.display_index == 3 for h in session.controller.atom_hit_map())
        session.execute(TerminalAction("set_scale", {"columns_per_angstrom": 8}))
        assert session.controller.columns_per_angstrom == 8
        assert session.reset().screen_hash == initial.screen_hash
    finally:
        session.close()


def test_bad_scale_is_atomic():
    ctrl = TerminalViewController(scene(10), columns_per_angstrom=6)
    before = ctrl.state
    for bad in (0, -1, 33, float("nan"), True):
        with pytest.raises(ValueError):
            ctrl.set_scale(bad)
    with pytest.raises(ValueError, match="perspective"):
        ctrl.set_camera(projection="perspective")
    assert ctrl.state == before


def flat_controller(**options):
    camera = Camera(azimuth=0, elevation=0, distance=100, target=np.zeros(3))
    return TerminalViewController(scene(100), camera=camera, width=81, height=25,
                                  show_axes=False, show_bonds=False, show_cell=False,
                                  show_depth=False, label_mode="element", mono=True, **options)


def test_entering_scale_centers_an_auto_fit_focus():
    ctrl = flat_controller()
    assert "toggle_scale" not in ctrl.observe().capabilities
    ctrl.focus_atom({"atom_id": "site:3"})
    ctrl.toggle_scale()
    assert ctrl.columns_per_angstrom == 6
    hit = next(h for h in ctrl.atom_hit_map() if h.display_index == 3)
    assert (hit.row, hit.col) == (pytest.approx(12, abs=1), pytest.approx(40, abs=1))


@pytest.mark.parametrize("leave", ["fit", "set_scale"])
def test_toggle_returns_to_the_view_left_by_fit_or_set_scale(leave):
    ctrl = flat_controller(columns_per_angstrom=6)
    ctrl.zoom(factor=2)
    ctrl.pan(dx=0.01)
    local = ctrl.observe().frame
    ctrl.fit() if leave == "fit" else ctrl.set_scale(None)
    assert ctrl.columns_per_angstrom is None
    assert "toggle_scale" in ctrl.observe().capabilities
    assert ctrl.toggle_scale().frame == local


def test_textual_toggle_and_resize():
    from mat_viewer.tui.app import CrystalTUI

    async def exercise():
        app = CrystalTUI(scene(10), mono=True, columns_per_angstrom=7)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.press("right", "o")
            scale = app.controller.state.viewport.scale
            await pilot.press("v")
            assert app.controller.columns_per_angstrom is None
            await pilot.resize_terminal(80, 24)
            await pilot.press("v", "e")
            assert app.controller.state.viewport.scale == pytest.approx(scale)

    asyncio.run(exercise())
