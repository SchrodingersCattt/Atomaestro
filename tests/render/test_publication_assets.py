"""Generic bare-asset, camera-sidecar and geometry primitive contracts."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from mat_viewer.render.camera import CameraTransform
from mat_viewer.render.contracts import (
    CameraSpec, RenderPlan, RenderSpec, TextPrimitive, ViewportPlan,
)
from mat_viewer.render.geometry import sphere_primitive, unit_cell_primitive
from mat_viewer.render.isosurface_framing import DEFAULT_FRAMING_MARGIN
from mat_viewer.render.publication_assets import (
    bare_asset_plan, build_publication_plan, fit_camera_to_primitives,
    hkl_direction, materialise_asset_scene, projection_payload,
    render_publication_asset,
)


FIXTURE = Path(__file__).parents[1] / "fixtures" / "structures" / "synthetic_nacl.cif"


def simple_plan() -> RenderPlan:
    camera = CameraSpec.looking_along([1, -2, 8], target=[0.2, 0.1, 0.3], ortho_scale=4)
    return RenderPlan(
        width=321, height=240, background=(1, 1, 1, 1),
        viewports=(ViewportPlan(
            semantic_id="main", camera=camera,
            primitives=(
                sphere_primitive("one", [0, 0, 0], 1.0, "#226699"),
                unit_cell_primitive("unit-cell", np.eye(3) * 3),
                TextPrimitive("title", (0, 0, 0), "decorative text"),
            ),
        ),),
        metadata={"atom_property_color": {"show_colorbar": True}, "show_compass": True},
    )


def test_bare_asset_removes_text_and_decoration_metadata():
    plan = bare_asset_plan(simple_plan())
    assert plan.background == (0, 0, 0, 0)
    assert plan.viewports[0].primitives[0].__class__ is not TextPrimitive
    assert all(p.__class__ is not TextPrimitive for p in plan.viewports[0].primitives)
    assert "atom_property_color" not in plan.metadata
    assert all(p.semantic_id != "unit-cell" for p in plan.viewports[0].primitives)
    assert "show_compass" not in plan.metadata
    assert plan.viewports[0].rect == (0, 0, 1, 1)
    from mat_viewer.render.cpu.raster import render_rgba
    image = render_rgba(plan)
    assert image.shape == (240, 321, 4)
    assert image[0, 0].tolist() == [0, 0, 0, 0]


def test_projection_sidecar_matches_camera_exactly():
    plan = simple_plan()
    payload = projection_payload(plan)
    expected_pp = plan.height / (2 * plan.viewports[0].camera.ortho_scale)
    assert np.isclose(payload["px_per_angstrom"], expected_pp)
    transform = CameraTransform(plan.viewports[0].camera, plan.width, plan.height)
    points = np.array([[0.1, -0.2, 0.4], [1.0, 2.0, -3.0], [-3.0, 0.0, 5.0]])
    expected = transform.project_world(points).xy
    clip = np.column_stack([points, np.ones(len(points))]) @ np.asarray(payload["world_to_pixel"]).T
    actual = clip[:, :2] / clip[:, 3:]
    assert np.allclose(actual, expected, atol=1e-10)
    assert payload["image_size_px"] == [321, 240]
    assert payload["viewport_size_px"] == [321, 240]


def test_hkl_normal_is_not_a_real_lattice_uvw_direction():
    lattice = np.asarray([[3.0, 0.5, 0.0], [0.0, 4.0, 0.5], [0.0, 0.0, 7.0]])
    hkl = np.array([1, 1, 0])
    expected = np.linalg.inv(lattice) @ hkl
    expected /= np.linalg.norm(expected)
    assert np.allclose(hkl_direction(lattice, hkl), expected)
    real_lattice_direction = hkl @ lattice
    assert not np.allclose(hkl_direction(lattice, hkl), real_lattice_direction / np.linalg.norm(real_lattice_direction))


def test_physical_scale_lock_is_reproducible_across_image_sizes():
    first = build_publication_plan(
        FIXTURE,
        render=RenderSpec(width=240, height=180, show_axes=False, show_labels=False),
        px_per_angstrom=12.0,
    )
    second = build_publication_plan(
        FIXTURE,
        render=RenderSpec(width=480, height=360, show_axes=False, show_labels=False),
        px_per_angstrom=24.0,
    )
    assert projection_payload(first)["px_per_angstrom"] == 12.0
    assert projection_payload(second)["px_per_angstrom"] == 24.0
    a = first.viewports[0].camera
    b = second.viewports[0].camera
    assert np.allclose(a.position, b.position)
    assert np.allclose(a.target, b.target)


def test_semantic_groups_scalar_values_edges_and_contacts():
    nodes = [[0.0, 0.0, 0.0], [4.0, 0.0, 0.0]]
    plan = build_publication_plan(
        FIXTURE,
        atom_groups=({"atom_indices": [0], "color_override": "#123456", "alpha": 0.37},),
        scalar_values=[0.0] * len(materialise_asset_scene(FIXTURE)["atoms"]),
        cmap="viridis",
        render=RenderSpec(width=200, height=180, shading="flat", lighting="unlit"),
        net_edges={"nodes": nodes, "edges": [[0, 1]], "radius": 0.05, "color": "#357890"},
        dashed_contacts=[{"start": nodes[0], "end": nodes[1], "dash": [3.0, 2.0]}],
    )
    primitives = plan.viewports[0].primitives
    assert any(p.metadata.get("kind") == "net_edge" for p in primitives)
    contact = next(p for p in primitives if p.metadata.get("display_only") and p.semantic_id == "bond-annotation:contact:0")
    assert contact.dash == (3.0, 2.0)
    assert plan.metadata["atom_property_color"]
    assert any(p.metadata.get("kind") == "atom" and p.metadata.get("atom_index") == 0 and p.rgba[3] == 0.37 for p in primitives)


def test_semantic_atom_opacity_also_applies_to_ordinary_molecular_bonds():
    scene = {
        "atoms": [
            {"label": "C1", "elem": "C", "cart": [0, 0, 0]},
            {"label": "C2", "elem": "C", "cart": [1.4, 0, 0]},
        ],
        "bonds": [{"i": 0, "j": 1}],
        "matrix": np.eye(3) * 10,
    }
    plan = build_publication_plan(
        scene,
        atom_groups=[{
            "selector": {"labels": ["C1", "C2"]},
            "color": "#006D77", "alpha": 0.27,
        }],
        render={"show_cell": False, "shading": "flat", "lighting": "unlit"},
    )
    atoms = [p for p in plan.primitives if p.metadata.get("kind") == "atom"]
    bonds = [p for p in plan.primitives if p.metadata.get("kind") == "bond"]
    assert len(atoms) == 2 and bonds
    assert all(p.rgba[:3] == (0.0, 109 / 255, 119 / 255) for p in atoms + bonds)
    assert all(p.rgba[3] == 0.27 for p in atoms + bonds)


def test_repeat_fractional_crop_and_component_completion():
    original = materialise_asset_scene(FIXTURE)["atoms"]
    repeated = materialise_asset_scene(FIXTURE, supercell=(2, 1, 1))["atoms"]
    assert len(repeated) > len(original)
    cropped = materialise_asset_scene(
        FIXTURE,
        supercell=(2, 1, 1),
        plane_bounds={"hkl": (1, 0, 0), "range": (0.0, 0.50)},
        complete_molecules=True,
    )["atoms"]
    assert 0 < len(cropped) <= len(repeated)


def test_direct_polyhedra_remain_geometry_primitives():
    scene = materialise_asset_scene(FIXTURE)
    scene["polyhedra"] = [{
        "vertices": [[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]],
        "faces": [[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]],
        "color": "#5A7080", "opacity": 0.20, "edge_opacity": 0.65,
    }]
    from mat_viewer.render.planning import prepare_render
    plan = prepare_render(scene, render=RenderSpec(shading="flat", lighting="unlit"))
    assert any(p.metadata.get("kind") == "polyhedron" and p.vertex_normals is None for p in plan.viewports[0].primitives)


def test_asset_and_sidecar_written_together(tmp_path):
    output = tmp_path / "asset.png"
    result = render_publication_asset(FIXTURE, output, px_per_angstrom=15.0)
    assert result["ok"]
    image = Image.open(output)
    assert image.mode == "RGBA"
    assert image.getpixel((0, 0)) == (0, 0, 0, 0)
    sidecar = json.loads(output.with_suffix(".projection.json").read_text())
    assert sidecar["schema"] == "atomaestro.projection/v1"
    assert sidecar["image_size_px"] == list(image.size)
    assert sidecar["px_per_angstrom"] == 15.0


def _assert_display_colours(plan, values):
    from mat_viewer.properties import (
        AtomPropertyColorSpec, map_property_colors, resolve_property_scale,
    )
    spec = AtomPropertyColorSpec(fields=("asset_scalar",), colormap="viridis", show_colorbar=False)
    expected = map_property_colors(values, resolve_property_scale([values], spec), nan_color=spec.nan_color)
    for primitive in plan.viewports[0].primitives:
        if primitive.metadata.get("kind") != "atom":
            continue
        index = primitive.metadata["atom_index"]
        expected_rgb = tuple(float(v) / 255.0 for v in expected[index][:3])
        assert np.allclose(primitive.rgba[:3], expected_rgb, atol=1e-5)


def test_display_scalar_channel_not_confused_with_source_indices():
    from mat_viewer.properties import DisplayPropertyContext

    assert issubclass(DisplayPropertyContext, __import__("mat_viewer.properties", fromlist=["SourcePropertyContext"]).SourcePropertyContext)
    values = np.linspace(0.0, 1.0, len(materialise_asset_scene(FIXTURE)["atoms"]))
    base = build_publication_plan(FIXTURE, scalar_values=values)
    _assert_display_colours(base, values)


def test_display_scalar_channel_repeat_and_crop():
    repeated_atoms = materialise_asset_scene(FIXTURE, supercell=(2, 1, 1))["atoms"]
    values = np.linspace(0.0, 1.0, len(repeated_atoms))
    repeated = build_publication_plan(
        FIXTURE, scalar_values=values, supercell=(2, 1, 1),
    )
    _assert_display_colours(repeated, values)
    cropped_atoms = materialise_asset_scene(
        FIXTURE,
        plane_bounds={"hkl": (1, 0, 0), "range": (0.0, 0.49)},
        complete_molecules=True,
    )["atoms"]
    cropped = build_publication_plan(
        FIXTURE, scalar_values=np.linspace(0, 1, len(cropped_atoms)),
        plane_bounds={"hkl": (1, 0, 0), "range": (0.0, 0.49)},
        complete_molecules=True,
    )
    _assert_display_colours(cropped, np.linspace(0, 1, len(cropped_atoms)))



def test_camera_point_filter_and_polyhedra():
    hidden = {"label": "hidden", "elem": "H", "cart": [100, 0, 0], "frac": [10, 0, 0]}
    visible = {"label": "visible", "elem": "C", "cart": [0, 0, 0], "frac": [0, 0, 0]}
    scene = {"atoms": [visible, hidden], "bonds": [], "matrix": np.eye(3) * 10, "M": np.eye(3) * 10}
    plan = build_publication_plan(
        scene,
        render=RenderSpec(show_hydrogen=False, show_cell=False, shading="flat"),
        polyhedra=[{"vertices": [[90, 0, 0], [100, 0, 0], [90, 1, 0], [90, 0, 1]],
                    "faces": [[0, 1, 2], [0, 3, 1], [0, 2, 3], [1, 3, 2]]}],
        net_edges={"nodes": [[0, 0, 0], [200, 0, 0]], "edges": [[0, 1]], "radius": 0.05},
        dashed_contacts=[],
    )
    assert plan.viewports[0].camera.target[0] > 50
    assert any(p.metadata.get("kind") == "net_edge" and p.vertex_normals is None for p in plan.viewports[0].primitives)


def test_camera_ignores_atom_level_visibility_override():
    atoms = [
        {"label": "near", "elem": "He", "cart": [0, 0, 0], "frac": [0, 0, 0]},
        {"label": "far", "elem": "He", "cart": [100, 0, 0], "frac": [10, 0, 0]},
    ]
    plan = build_publication_plan(
        {"atoms": atoms, "bonds": [], "matrix": np.eye(3) * 10, "M": np.eye(3) * 10},
        atom_groups=[{"selector": {"labels": ["far"]}, "visible": False}],
    )
    assert abs(plan.viewports[0].camera.target[0]) < 1e-8


def test_complete_graph_convergence_is_explicit():
    from mat_viewer.transforms.core import atoms_completing_fragment
    atoms = [
        {"label": "A", "cart": [0, 0, 0], "frac": [0, 0, 0]},
        {"label": "B", "cart": [0.5, 0, 0], "frac": [0.5, 0, 0]},
    ]
    bonds = [{"left": 0, "right": 1, "right_image_shift": (1, 0, 0)}]
    sites = [{"global_index": 0}, {"global_index": 1}]
    with __import__("pytest").raises(ValueError, match="did not converge"):
        atoms_completing_fragment(
            atoms, np.eye(3), seed_indices=[0], source_atoms=atoms,
            site_records=sites, bond_records=bonds, max_hops=1,
            require_convergence=True,
        )
    completed = atoms_completing_fragment(
        atoms, np.eye(3), seed_indices=[0], source_atoms=atoms,
        site_records=sites, bond_records=bonds, max_hops=2,
        require_convergence=True,
    )
    assert len(completed) == 2


def test_partial_viewport_sidecar_uses_raster_bounds():
    plan = simple_plan()
    viewport = plan.viewports[0]
    fraction = (0.125, 0.125, 0.5, 0.5)
    partial = __import__("dataclasses").replace(
        plan,
        viewports=(__import__("dataclasses").replace(viewport, rect=fraction),),
    )
    payload = projection_payload(partial)
    assert payload["viewport_size_px"] == [161, 120]


def test_real_cli_honours_source_frame_size_and_topology(tmp_path, monkeypatch):
    monkeypatch.chdir(Path(__file__).parents[2])
    config = tmp_path / "options.json"
    config.write_text(json.dumps({
        "render_spec": {"width": 213, "height": 149},
        "complete_molecules": True,
    }))
    from PIL import Image
    from mat_viewer.cli import main
    output = tmp_path / "cli.png"
    result = main([
        "render", str(FIXTURE), "-o", str(output), "--backend", "cpu",
        "--frame", "0", "--bare-asset", "--asset-config", str(config),
        "--polyhedron", '{"center":"Na","ligand":"Cl","level":"atom"}',
        "--json",
    ])
    assert result is None
    with Image.open(output) as image:
        assert image.size == (213, 149)
    assert output.with_suffix(".projection.json").is_file()


def test_network_guides_do_not_reuse_contact_identifiers():
    atoms = [
        {"label": "alpha", "elem": "C", "cart": [0.0, 0.0, 0.0]},
        {"label": "beta", "elem": "C", "cart": [2.0, 1.0, 1.0]},
    ]
    source = {
        "atoms": atoms, "bonds": [], "matrix": np.eye(3) * 10, "M": np.eye(3) * 10,
        "bond_annotations": [{"id": "contact:0", "start": atoms[0]["cart"],
                              "end": atoms[1]["cart"], "style": {"width_px": 0.4}}],
    }
    plan = build_publication_plan(
        source,
        net_edges=[{"start": [0, 0, 1], "end": [1, 1, 1], "color": "#8A6F28"}],
    )
    ids = [p.semantic_id for p in plan.viewports[0].primitives]
    assert len(ids) == len(set(ids))


def _single_cell_scene(atoms):
    return {"atoms": atoms, "bonds": [], "matrix": np.eye(3) * 10, "M": np.eye(3) * 10}


_FIT_RENDER = {"show_cell": False, "width": 200, "height": 150}


def _sphere_extremes_ndc(plan):
    """Project each analytic sphere's screen/depth extremes with the final camera."""
    viewport = plan.viewports[0]
    transform = CameraTransform(viewport.camera, plan.width, plan.height)
    basis = np.vstack((transform.right, transform.up, transform.forward))
    spheres = [p for p in viewport.primitives if p.metadata.get("_raster_shape") == "sphere"]
    assert spheres
    points = []
    for primitive in spheres:
        centre = np.asarray(primitive.metadata["_raster_center"], dtype=float)
        radius = float(primitive.metadata["_raster_radius"])
        points.extend(centre + sign * radius * axis for axis in basis for sign in (-1.0, 1.0))
    projected = transform.project_world(np.asarray(points))
    # ``visible`` requires -1 <= ndc <= 1 on both screen axes and near <= depth <= far.
    assert projected.visible.all()
    return float(np.abs(projected.ndc[:, :2]).max()), spheres


def test_auto_frame_contains_a_single_atom_with_a_large_radius_override():
    # Fitting atom centres alone gave a 0.56 Å half-height window here.
    plan = build_publication_plan(
        _single_cell_scene([
            {"label": "C1", "elem": "C", "cart": [1.0, 2.0, 3.0], "atom_radius": 6.0},
        ]),
        render=_FIT_RENDER,
    )
    extent, spheres = _sphere_extremes_ndc(plan)
    assert spheres[0].metadata["_raster_radius"] > 1.0
    assert np.allclose(plan.viewports[0].camera.target, [1.0, 2.0, 3.0], atol=1e-9)
    assert extent == pytest.approx(1.0 / DEFAULT_FRAMING_MARGIN, rel=1e-9)


def test_auto_frame_contains_an_edge_atom_with_a_large_radius_override():
    # Centre-only framing centred the window at x=3 and cut the large sphere.
    plan = build_publication_plan(
        _single_cell_scene([
            {"label": "C1", "elem": "C", "cart": [0.0, 0.0, 0.0]},
            {"label": "C2", "elem": "C", "cart": [6.0, 0.0, 0.0], "atom_radius": 6.0},
        ]),
        render=_FIT_RENDER,
    )
    extent, spheres = _sphere_extremes_ndc(plan)
    radii = sorted(float(p.metadata["_raster_radius"]) for p in spheres)
    assert radii[-1] > 2.0 * radii[0]
    assert extent == pytest.approx(1.0 / DEFAULT_FRAMING_MARGIN, rel=1e-9)


def _unit_sphere_samples(count: int) -> np.ndarray:
    index = np.arange(count) + 0.5
    polar = np.arccos(1.0 - 2.0 * index / count)
    azimuth = np.pi * (1.0 + 5.0 ** 0.5) * index
    return np.column_stack((
        np.cos(azimuth) * np.sin(polar), np.sin(azimuth) * np.sin(polar), np.cos(polar),
    ))


def test_fit_camera_to_primitives_contains_ellipsoid_and_cylinder_surfaces():
    from mat_viewer.render.geometry import (
        cylinder_primitive, ellipsoid_primitive, ellipsoid_principal_axes,
    )

    displacement = np.array([[0.6, 0.1, 0.0], [0.1, 0.05, 0.0], [0.0, 0.0, 0.02]])
    centre = np.array([0.5, -0.25, 0.0])
    start, end, radius = np.array([3.0, 0.0, 0.0]), np.array([3.0, 0.0, 2.0]), 0.4
    primitives = [
        ellipsoid_primitive("ellipsoid", centre, displacement, "#335577"),
        cylinder_primitive("cylinder", start, end, radius, "#777777"),
    ]
    base = CameraSpec.looking_along([0.3, -0.2, 1.0], up=[0.0, 1.0, 0.0])
    camera = fit_camera_to_primitives(base, primitives, width=240, height=180)

    def direction(spec):
        vector = np.asarray(spec.position) - np.asarray(spec.target)
        return vector / np.linalg.norm(vector)

    assert np.allclose(direction(camera), direction(base))
    assert camera.up == base.up
    # Independent dense samples of the true surfaces, not of the tessellation.
    lengths, axes = ellipsoid_principal_axes(displacement, probability=0.5)
    ellipsoid_points = centre + (_unit_sphere_samples(4000) * lengths) @ axes.T
    angles = np.linspace(0.0, 2.0 * np.pi, 361)
    rim = np.column_stack((np.cos(angles), np.sin(angles), np.zeros_like(angles))) * radius
    cylinder_points = np.vstack([
        start + t * (end - start) + rim for t in np.linspace(0.0, 1.0, 21)
    ])
    projected = CameraTransform(camera, 240, 180).project_world(
        np.vstack((ellipsoid_points, cylinder_points))
    )
    assert projected.visible.all()
    extent = float(np.abs(projected.ndc[:, :2]).max())
    assert 1.0 / DEFAULT_FRAMING_MARGIN - 1e-2 < extent <= 1.0 / DEFAULT_FRAMING_MARGIN + 1e-9


@pytest.mark.parametrize("request_kwargs", [
    {"projection": "perspective"},
    {"camera": CameraSpec(projection="perspective")},
    {"camera": CameraSpec(projection="perspective"), "px_per_angstrom": 10.0},
])
def test_perspective_publication_request_is_rejected(request_kwargs):
    scene = _single_cell_scene([{"label": "C1", "elem": "C", "cart": [0.0, 0.0, 0.0]}])
    with pytest.raises(ValueError, match="perspective publication output is not supported yet"):
        build_publication_plan(scene, render=_FIT_RENDER, **request_kwargs)


def _cli_render(tmp_path, monkeypatch, *extra):
    monkeypatch.chdir(Path(__file__).parents[2])
    from mat_viewer.cli import main

    output = tmp_path / "scaled.png"
    sidecar = tmp_path / "scaled.projection.json"
    result = main([
        "render", str(FIXTURE), "-o", str(output), "--backend", "cpu",
        "--frame", "0", "--width", "160", "--height", "120",
        "--projection-json", str(sidecar), "--json", *extra,
    ])
    return result, output, sidecar


@pytest.mark.parametrize("extra", [(), ("--hkl", "1", "0", "0")])
def test_real_cli_px_per_angstrom_reaches_the_asset_camera(tmp_path, monkeypatch, extra):
    # ``--px-per-angstrom`` used to crash in the CLI adapter (``tuple(float)``).
    result, output, sidecar = _cli_render(
        tmp_path, monkeypatch, "--px-per-angstrom", "20", *extra,
    )
    assert result is None
    with Image.open(output) as image:
        assert image.size == (160, 120)
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    assert payload["px_per_angstrom"] == pytest.approx(20.0, rel=1e-12)
    assert payload["projection"] == "orthographic"


@pytest.mark.parametrize("extra", [(), ("--hkl", "1", "0", "0")])
def test_real_cli_rejects_perspective_publication_asset(tmp_path, monkeypatch, capsys, extra):
    with pytest.raises(SystemExit) as excinfo:
        _cli_render(
            tmp_path, monkeypatch, "--perspective", "--px-per-angstrom", "20", *extra,
        )
    assert excinfo.value.code == 2
    assert "perspective publication output is not supported yet" in capsys.readouterr().err


def test_asset_guides_leave_caller_annotations_unchanged_on_reuse():
    scene = _single_cell_scene([{"label": "C1", "elem": "C", "cart": [0, 0, 0]}])
    segment = {"start": [0, 0, 0], "end": [1, 0, 0]}
    original = {"id": "existing", **segment}
    scene["bond_annotations"] = [original]
    kwargs = {"net_edges": [segment], "dashed_contacts": [segment]}
    first = build_publication_plan(scene, **kwargs)
    assert scene["bond_annotations"] == [original]
    ids = {primitive.semantic_id for primitive in first.primitives}
    assert {"bond-annotation:existing", "bond-annotation:contact:0",
            "bond-annotation:contact:net-edge:0"} <= ids
    assert build_publication_plan(scene, **kwargs).fingerprint() == first.fingerprint()


def test_projection_pixel_centres_agree_with_raster_samples():
    from mat_viewer.render.cpu.raster import render_rgba

    scene = _single_cell_scene([{"label": "C1", "elem": "C", "cart": [0, 0, 0]}])
    plan = build_publication_plan(scene, bare_asset=True, render={"width": 121, "height": 101})
    sidecar = projection_payload(plan)
    rows, cols = np.nonzero(render_rgba(plan)[:, :, 3])
    projected = np.asarray(sidecar["world_to_pixel"]) @ np.array([0, 0, 0, 1])
    assert np.allclose(projected[:2] / projected[3], [cols.mean() + 0.5, rows.mean() + 0.5])
    assert "(i + 0.5, j + 0.5)" in sidecar["pixel_centres"]


@pytest.mark.parametrize("orientation, expected", [
    ({"hkl": [1, 0, 0]}, [1, 0, 0]),
    ({"view_axis": "b"}, [0, 1, 0]),
    ({"camera": {"position": [10, 0, 0], "target": [0, 0, 0], "up": [0, 0, 1]}}, [1, 0, 0]),
])
def test_asset_cli_reads_orientation_before_fitting(tmp_path, monkeypatch, orientation, expected):
    config = tmp_path / "asset.json"
    config.write_text(json.dumps({**orientation, "bare_asset": True}))
    _, output, sidecar = _cli_render(tmp_path, monkeypatch, "--asset-config", str(config), "--bare-asset")
    payload = json.loads(sidecar.read_text())
    assert np.allclose(payload["camera_basis"]["toward_camera"], expected)
    with Image.open(output) as image:
        assert image.getpixel((0, 0))[3] == 0


def test_asset_cli_uses_shared_render_controls(tmp_path, monkeypatch):
    args = ("--hkl", "1", "0", "0", "--bare-asset", "--px-per-angstrom", "10")
    _, output, _ = _cli_render(tmp_path, monkeypatch, *args, "--atom-scale", "0.3")
    with Image.open(output) as image:
        small = np.count_nonzero(np.asarray(image)[:, :, 3])
    # Exceed the ball-and-stick minimum radius imposed by the bond size.
    _cli_render(tmp_path, monkeypatch, *args, "--atom-scale", "3")
    with Image.open(output) as image:
        assert np.count_nonzero(np.asarray(image)[:, :, 3]) > small > 0


def test_asset_cli_rejects_explicit_batch(tmp_path, monkeypatch, capsys):
    with pytest.raises(SystemExit) as error:
        _cli_render(tmp_path, monkeypatch, "--renderer", "batch")
    assert error.value.code == 2
    assert "--renderer batch does not support" in capsys.readouterr().err


@pytest.mark.filterwarnings("ignore:Slab construction omits attached chemistry:UserWarning")
@pytest.mark.filterwarnings(r"ignore:[0-9]+ bonds of periodic components end at the slab surfaces:UserWarning")
def test_slab_indexed_view_uses_transformed_lattice():
    slab = {"miller": (1, 1, 0), "layers": 1}
    scene = materialise_asset_scene(FIXTURE, slab=slab)
    assert np.allclose(scene["matrix"], scene["M"])
    hkl = (1, 0, 0)
    plan = build_publication_plan(FIXTURE, slab=slab, hkl=hkl)
    normal = projection_payload(plan)["camera_basis"]["toward_camera"]
    assert np.allclose(normal, hkl_direction(scene["M"], hkl))


def test_asset_respects_explicit_strict_unit_cell():
    view = {"display": "unit_cell", "include_boundary_replicas": False}
    scene = materialise_asset_scene(FIXTURE, view=view)
    assert scene["unit_cell_boundary_replicas"] is False
    assert len(scene["atoms"]) == 8
    plan = build_publication_plan(FIXTURE, view=view, render={"representation": "ball"})
    assert sum(p.metadata.get("kind") == "atom" for p in plan.primitives) == 8


def test_asset_cli_frames_repeated_primitives(tmp_path, monkeypatch):
    # Default fade on. The closed 4x1x1 block spans [0, 4a] x [0, a] x [0, a]
    # (a = 5.64 A) and gets one stub of a/2 on every face, so the drawn
    # geometry is symmetric about the block centre (2a, a/2, a/2).
    _, output, sidecar = _cli_render(
        tmp_path, monkeypatch, "--bare-asset", "--repeat", "4", "1", "1",
    )
    with Image.open(output) as image:
        x0, y0, x1, y1 = image.getbbox()
        assert 0 < x0 < x1 < image.width
        assert 0 < y0 < y1 < image.height
    target = json.loads(sidecar.read_text())["camera"]["target"]
    assert target == pytest.approx([11.28, 2.82, 2.82], abs=0.1)


def test_asset_cli_rejects_projection_collision_before_writing(tmp_path, monkeypatch, capsys):
    output = tmp_path / "scaled.png"
    output.write_bytes(b"previous image")
    with pytest.raises(SystemExit) as error:
        _cli_render(tmp_path, monkeypatch, "--projection-json", str(output))
    assert error.value.code == 2
    assert "paths must be distinct" in capsys.readouterr().err
    assert output.read_bytes() == b"previous image"


def test_endpoint_group_cannot_brighten_disordered_bond():
    from mat_viewer.style.disorder import bond_effective_opacity

    atom = {"_render_opacity_group_id": "context", "_render_opacity_scale": 0.6}
    bond = {"is_disordered": True, "occ": 0.3}
    assert bond_effective_opacity(bond, {"disorder": "opacity"}, atom_i=atom) == 0.3
    assert bond_effective_opacity(bond, {"disorder": "none"}, atom_i=atom) == 0.6
    bond.update(_render_opacity_group_id="override", _render_opacity_scale=0.8)
    assert bond_effective_opacity(bond, {"disorder": "opacity"}, atom_i=atom) == 0.8


@pytest.mark.filterwarnings("ignore:Slab construction omits attached chemistry:UserWarning")
@pytest.mark.filterwarnings(r"ignore:[0-9]+ bonds of periodic components end at the slab surfaces:UserWarning")
def test_asset_cli_resolves_reciprocal_axis_after_slab(tmp_path, monkeypatch):
    config = tmp_path / "slab.json"
    slab = {"miller": [1, 1, 0], "layers": 1}
    config.write_text(json.dumps({"slab": slab}))
    _, _, sidecar = _cli_render(tmp_path, monkeypatch, "--asset-config", str(config), "--camera-axis", "a*")
    scene = materialise_asset_scene(FIXTURE, slab=slab)
    direction = json.loads(sidecar.read_text())["camera_basis"]["toward_camera"]
    assert np.allclose(direction, hkl_direction(scene["M"], (1, 0, 0)))


def test_asset_cli_rejects_strategy_with_indexed_view(tmp_path, monkeypatch, capsys):
    with pytest.raises(SystemExit) as error:
        _cli_render(tmp_path, monkeypatch, "--view-strategy", "largest_face", "--hkl", "1", "0", "0")
    assert error.value.code == 2
    assert "--view-strategy cannot be combined with --hkl" in capsys.readouterr().err


def test_asset_cli_merges_view_and_reports_the_recommendation(tmp_path, monkeypatch, capsys):
    config = tmp_path / "strict.json"
    config.write_text(json.dumps({"view": {"display": "unit_cell"}}))
    # Default fade switch (unset). A strict cell resolves it to off and
    # reports one notice, so only the core is drawn: sites at 0 and a/2 on
    # each axis (a = 5.64 A), centre a/4 = 1.41. (With an explicit
    # --fade-periodic-bonds the a/2 stubs on both sides give [-a/2, a],
    # the same centre.)
    flags = ("--no-boundary-replicas", "--view-strategy", "largest_face", "--bare-asset")
    _cli_render(tmp_path, monkeypatch, *flags)
    expected = json.loads(capsys.readouterr().out)
    _, _, sidecar = _cli_render(tmp_path, monkeypatch, *flags, "--asset-config", str(config))
    actual = json.loads(capsys.readouterr().out)
    assert actual["output_sha256"] == expected["output_sha256"]
    assert actual["plan_sha256"] == expected["plan_sha256"]
    assert np.allclose(actual["camera_fit"]["target"], expected["camera_fit"]["target"])
    # Na and Cl are drawn at different radii (0.20 x vdW: 0.454 and 0.35 Å;
    # both were 0.30 Å), so the box centre sits within 0.1 Å of a/4.
    assert np.allclose(actual["camera_fit"]["target"], [1.41] * 3, atol=0.1)
    from mat_viewer.render.periodic_fade import STRICT_CELL_FADE_NOTICE

    assert actual["warnings"].count(STRICT_CELL_FADE_NOTICE) == 1
    assert actual["camera_fit"]["viewpoint"]["requested_strategy"] == "largest_face"
    assert actual["camera_fit"]["target"] == json.loads(sidecar.read_text())["camera"]["target"]
