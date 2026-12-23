"""Outlines, halos, dashed bonds, occupancy sectors and depth fading."""

from __future__ import annotations

import json

import numpy as np
import pytest

from mat_viewer.cli import main
from mat_viewer.render.atom_marks import dash_intervals
from mat_viewer.render.cli_groups import parse_group_arguments
from mat_viewer.render.contracts import CameraSpec, RenderSpec
from mat_viewer.render.cpu.raster import render_rgba
from mat_viewer.render.cpu.vector import render_vector
from mat_viewer.render.gpu_errors import GPUUnsupportedError
from mat_viewer.render.gpu_packets import lower_render_plan
from mat_viewer.render.planning import prepare_render

PX = 40.0
SIZE = 320
RED, BLUE = (255, 0, 0), (0, 0, 255)


def _scene(bonded: bool = True) -> dict:
    """Two carbon atoms 3 Å apart; the second one lies 4 Å further back."""
    atoms = [
        {"elem": "C", "label": "C1", "cart": [-1.5, 0.0, 0.0], "color": "#808080", "atom_radius": 3.0},
        {"elem": "C", "label": "C2", "cart": [1.5, 0.0, -4.0], "color": "#808080", "atom_radius": 3.0},
    ]
    return {"atoms": atoms, "bonds": [{"i": 0, "j": 1}] if bonded else []}


def _plan(scene, atom_groups=(), bond_groups=(), projection="orthographic", **spec):
    camera = CameraSpec(
        position=(0.0, 0.0, 60.0), target=(0.0, 0.0, 0.0), up=(0.0, 1.0, 0.0),
        projection=projection, ortho_scale=SIZE / 2.0 / PX, near=1.0, far=120.0,
        fov_y_deg=8.0,
    )
    render = RenderSpec(width=SIZE, height=SIZE, scale=1, lighting="unlit", show_cell=False, **spec)
    return prepare_render(
        scene, camera=camera, render=render,
        atom_groups=[dict(rule) for rule in atom_groups],
        bond_groups=[dict(rule) for rule in bond_groups],
    )


def _pixel(image, x, y):
    """RGB at (x, y) Å from the image centre, y up."""
    return tuple(int(v) for v in image[int(SIZE / 2 - y * PX), int(SIZE / 2 + x * PX), :3])


def _by_id(plan, suffix):
    return [item for item in plan.primitives if item.semantic_id.endswith(suffix)]


ALL = {"all": True}


def test_no_mark_keys_leave_the_plan_unchanged():
    base = _plan(_scene(), atom_groups=[{"selector": ALL}], bond_groups=[{"selector": ALL}])
    assert all(item.metadata["kind"] in {"atom", "bond"} for item in base.primitives)
    faded = _plan(_scene(), atom_groups=[{"selector": ALL}], bond_groups=[{"selector": ALL}],
                  depth_fade=0.0)
    assert faded.fingerprint() == base.fingerprint()


@pytest.mark.parametrize("projection", ["orthographic", "perspective"])
def test_outline_lies_just_inside_the_silhouette(projection):
    scene = _scene(bonded=False)
    plan = _plan(scene, projection=projection, atom_groups=[
        {"selector": {"labels": ["C1"]}, "outline_width": 0.1, "outline_color": "#FF0000"}])
    image = render_rgba(plan)
    plain = render_rgba(_plan(scene, projection=projection))
    changed = np.any(image != plain, axis=2)
    # Same silhouette: the outline adds nothing outside the sphere.
    assert np.array_equal(np.any(image[..., :3] != 255, axis=2), np.any(plain[..., :3] != 255, axis=2))
    red = np.all(image[..., :3] == RED, axis=2)
    assert np.array_equal(red, changed)
    area = red.sum()
    if projection == "orthographic":
        assert area == pytest.approx(np.pi * (0.6**2 - 0.5**2) * PX**2, rel=0.05)
        assert _pixel(image, -1.5 + 0.55, 0.0) == RED
    assert area > 0


def test_outline_without_color_is_a_darker_shade_of_the_atom():
    plan = _plan(_scene(), atom_groups=[{"selector": ALL, "outline_width": 0.1}])
    outline = _by_id(plan, "C1:outline")[0]
    assert outline.rgba[:3] == pytest.approx((0.35 * 128 / 255,) * 3)


def test_dashed_outline_has_gaps_and_keeps_its_width_in_angstrom():
    plan = _plan(_scene(bonded=False), atom_groups=[{
        "selector": {"labels": ["C1"]}, "outline_width": 0.1, "outline_color": "#FF0000",
        "outline_dash": [0.2, 0.2]}])
    red = np.all(render_rgba(plan)[..., :3] == RED, axis=2).sum()
    ring = np.pi * (0.6**2 - 0.5**2) * PX**2
    assert red == pytest.approx(ring / 2, rel=0.08)


def test_back_halo_hides_nothing_and_front_halo_hides_what_it_covers():
    scene = _scene()
    plain = render_rgba(_plan(scene))
    drawn = np.any(plain[..., :3] != 255, axis=2)
    # The far atom's halo reaches the bond, which is nearer to the eye.
    rule = {"selector": {"labels": ["C2"]}, "halo_width": 0.4, "halo_color": "#0000FF"}
    back = render_rgba(_plan(scene, atom_groups=[rule]))
    assert np.array_equal(back[drawn], plain[drawn])
    assert _pixel(back, 1.5 + 0.8, 0.0) == BLUE
    front = render_rgba(_plan(scene, atom_groups=[{**rule, "halo_layer": "front", "halo_gap": 0.2}]))
    assert _pixel(front, 1.5 - 1.0, 0.0) == BLUE  # over the bond
    assert _pixel(front, 1.5 + 0.7, 0.0) == (255, 255, 255)  # the gap


def test_dashed_bond_is_made_of_separate_cylinders_between_the_atoms():
    plan = _plan(_scene(), bond_groups=[{"selector": {"labels": ["C2-C1"]}, "dash": [0.4, 0.4]}])
    pieces = [item for item in plan.primitives if item.metadata["kind"] == "bond"]
    assert len(pieces) == 5
    start = np.array([-1.5, 0.0, 0.0])
    ends = [np.linalg.norm(np.asarray(item.metadata[key]) - start)
            for item in pieces for key in ("_raster_start", "_raster_end")]
    assert min(ends) == pytest.approx(0.6)
    assert max(ends) == pytest.approx(5.0 - 0.6)


def test_gaps_narrower_than_the_stick_stay_open_on_the_cpu():
    # The documented dash is finer than the default bond radius (0.15).
    rule = {"selector": {"labels": ["C2-C1"]}, "dash": [0.12, 0.1]}
    image = render_rgba(_plan(_scene(), bond_radius=0.15, bond_groups=[rule]))
    row = [_pixel(image, x, 0.0) == (255, 255, 255) for x in np.linspace(-0.8, 0.8, 161)]
    assert 0.3 < np.mean(row) < 0.6  # 0.1 of every 0.22
    solid = render_rgba(_plan(_scene(), bond_radius=0.15))
    assert not any(_pixel(solid, x, 0.0) == (255, 255, 255) for x in np.linspace(-0.8, 0.8, 161))


def test_dash_intervals_start_and_end_on_a_dash():
    parts = dash_intervals(2.0, (0.3, 0.2))
    assert parts[0][0] == 0.0
    assert parts[-1][1] == pytest.approx(1.0)
    assert all(low < high for low, high in parts)
    gaps = [b[0] - a[1] for a, b in zip(parts, parts[1:])]
    assert gaps == pytest.approx([(parts[0][1] - parts[0][0]) * 0.2 / 0.3] * len(gaps))
    assert dash_intervals(0.1, (0.3, 0.2)) == [(0.0, 1.0)]


def test_bond_outline_follows_both_edges():
    scene = _scene()
    scene["atoms"][1]["cart"] = [1.5, 0.0, 0.0]
    image = render_rgba(_plan(scene, bond_radius=0.2, bond_groups=[
        {"selector": ALL, "outline_width": 0.06, "outline_color": "#FF0000"}]))
    assert _pixel(image, 0.0, 0.17) == RED
    assert _pixel(image, 0.0, -0.17) == RED
    assert _pixel(image, 0.0, 0.0) == (128, 128, 128)


def _disordered():
    scene = _scene(bonded=False)
    scene["atoms"][0].update(occ=0.75, da="A", dg="1", is_disordered=True)
    return scene


def test_occupancy_sector_leaves_the_empty_fraction_in_the_background_colour():
    plan = _plan(_disordered(), disorder="sector")
    assert _by_id(plan, "C1")[0].rgba[3] == 1.0
    assert any("sectors" in message for message in plan.warnings)
    image = render_rgba(plan)
    # Empty quarter: counter-clockwise from the top, so the upper left.
    assert _pixel(image, -1.5 - 0.2, 0.2) == (255, 255, 255)
    for x, y in ((0.2, 0.2), (0.2, -0.2), (-0.2, -0.2)):
        assert _pixel(image, -1.5 + x, y) == (128, 128, 128)
    assert not _by_id(plan, "C2:sector")


def test_depth_fade_blends_toward_the_background():
    def color(plan, label):
        return _by_id(plan, label)[0].rgba[0]

    grey = 128 / 255
    thin = _plan(_scene(), depth_fade=0.4)
    assert color(thin, "C1") == pytest.approx(grey)
    assert color(thin, "C2") == pytest.approx(grey + (1 - grey) * 0.2)  # 4 of 8 Å
    deep = _plan(_scene(), depth_fade=0.4, depth_fade_span=1.0)
    assert color(deep, "C2") == pytest.approx(grey + (1 - grey) * 0.4)
    exempt = _plan(_scene(), depth_fade=0.4, atom_groups=[
        {"selector": {"labels": ["C2"]}, "depth_fade": False}])
    assert color(exempt, "C2") == pytest.approx(grey)
    dark = _plan(_scene(), depth_fade=0.4, background=(0.0, 0.0, 0.0, 1.0))
    assert color(dark, "C2") == pytest.approx(grey * 0.8)


def test_automatic_camera_frames_the_halo():
    plan = prepare_render(_scene(), render=RenderSpec(show_cell=False), atom_groups=[
        {"selector": ALL, "halo_width": 3.0, "halo_color": "#0000FF"}])
    image = render_rgba(plan)
    border = np.concatenate((image[0], image[-1], image[:, 0], image[:, -1]))
    assert np.all(border[:, :3] == 255)


def test_vector_output_draws_the_marks():
    plan = _plan(_scene(), atom_groups=[
        {"selector": {"labels": ["C1"]}, "outline_width": 0.1, "outline_color": "#FF0000",
         "halo_width": 0.3, "halo_color": "#0000FF"}])
    text = render_vector(plan, format="svg").data.decode().lower()
    assert "#ff0000" in text
    assert "#0000ff" in text


def test_atoms_without_a_sphere_are_reported():
    plan = _plan(_scene(), atom_groups=[{"selector": ALL, "style": "wireframe", "outline_width": 0.1}])
    assert any(message.startswith("2 atoms are not drawn as spheres") for message in plan.warnings)


def test_backends_that_cannot_keep_a_mark_say_so():
    plan = prepare_render(_scene(), render=RenderSpec(show_cell=False, backend="plotly", depth_fade=0.2))
    assert any("initial camera" in message for message in plan.warnings)
    marked = prepare_render(_scene(), render=RenderSpec(show_cell=False), atom_groups=[
        {"selector": ALL, "outline_width": 0.1}])
    with pytest.raises(GPUUnsupportedError, match="outline"):
        lower_render_plan(marked)


@pytest.mark.parametrize("rule", [
    {"outline_width": -0.1}, {"outline_dash": [0.1]}, {"halo_layer": "middle"},
    {"outline_dash": [0.1, 0.0]}, {"halo_color": "not-a-colour"},
])
def test_invalid_mark_values_are_rejected(rule):
    with pytest.raises(ValueError):
        _plan(_scene(), atom_groups=[{"selector": ALL, **rule}])


def test_clay_shades_a_sphere_more_strongly_than_matte():
    def spread(material):
        plan = _plan(_scene(bonded=False), surface_material=material)
        plan = prepare_render(_scene(bonded=False), camera=plan.camera, render=RenderSpec(
            width=SIZE, height=SIZE, scale=1, show_cell=False, surface_material=material))
        values = render_rgba(plan)[..., 0]
        values = values[values < 255]
        return int(values.max()) - int(values.min())

    assert spread("clay") > 1.5 * spread("matte")


def test_cli_accepts_marks_and_depth_fade(tmp_path, capsys):
    groups = parse_group_arguments(
        [["element:O", "outline-width=0.03", "outline-dash=0.1,0.08", "halo-layer=front",
          "halo-color=#FF0000", "depth-fade=false"]], kind="atom")
    assert groups[0]["outline_dash"] == [0.1, 0.08]
    assert groups[0]["depth_fade"] is False
    with pytest.raises(ValueError, match="halo_layer"):
        parse_group_arguments([["all", "halo_layer=middle"]], kind="atom")
    with pytest.raises(ValueError, match="unsupported bond group override"):
        parse_group_arguments([["all", "halo_width=1"]], kind="bond")
    source = tmp_path / "water.xyz"
    source.write_text("3\n\nO 0 0 0\nH 0.76 0.59 0\nH -0.76 0.59 0\n")
    output = tmp_path / "water.png"
    code = main([
        "render", str(source), "-o", str(output), "--width", "120", "--height", "90",
        "--depth-fade", "0.3", "--surface-material", "clay", "--json",
        "--atom-group", "all", "outline_width=0.03",
        "--bond-group", "all", "dash=0.1,0.1",
    ])
    assert code in (None, 0)
    assert json.loads(capsys.readouterr().out)["ok"] is True
    assert output.stat().st_size > 0
