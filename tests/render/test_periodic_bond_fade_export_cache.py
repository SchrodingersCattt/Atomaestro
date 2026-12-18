"""Periodic fade stubs in SVG/PDF vector export and the Plotly geometry cache."""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pytest

from mat_viewer.loader import build_bundle_scene
from mat_viewer.loader.structure_input import load_structure_input
from mat_viewer.render.camera import CameraTransform
from mat_viewer.render.contracts import CameraSpec
from mat_viewer.render.cpu.ramp_bands import VECTOR_RAMP_BANDS, ramp_band_polygons
from mat_viewer.render.periodic_fade import PERIODIC_FADE_RAMP, alpha_ramp_grid
from mat_viewer.render.planning import prepare_render

EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "periodic_bond_fade"
MOF = EXAMPLES / "mof_pcu_framework.cif"
CHAIN = EXAMPLES / "perovskite_1d_chain.cif"

VECTOR_DPI = 96
POINTS_PER_INCH = 72.0
OPACITY_TOLERANCE = 1.0e-3


def _scene(path: Path):
    loaded = load_structure_input(path)
    return build_bundle_scene(
        loaded.frames[0].bundle,
        display_mode="unit_cell",
        include_boundary_replicas=True,
    )


def _camera_for(scene) -> CameraSpec:
    center = np.mean([atom["cart"] for atom in scene["draw_atoms"]], axis=0)
    return CameraSpec(
        position=(18.0, 14.0, 12.0),
        target=tuple(float(v) for v in center),
        up=(0.0, 0.0, 1.0),
        projection="orthographic",
        ortho_scale=16.0,
        near=0.1,
        far=200.0,
    )


# ── P1-1: vector export honours the along-bond fade ─────────────────


def test_ramp_band_polygons_split_axially_with_raster_ramp():
    quad = np.asarray(
        [[0.0, -1.0, 0.0], [1.0, -1.0, 0.0], [1.0, 1.0, 0.0], [0.0, 1.0, 0.0]]
    )
    ramp = (0.3, 0.075)
    bands = ramp_band_polygons(quad, np.zeros(3), np.asarray([1.0, 0.0, 0.0]), ramp)
    assert len(bands) == VECTOR_RAMP_BANDS
    scales = [scale for _piece, scale in bands]
    assert scales == sorted(scales, reverse=True)
    for index, (piece, scale) in enumerate(bands):
        low, high = index / VECTOR_RAMP_BANDS, (index + 1) / VECTOR_RAMP_BANDS
        assert np.all(piece[:, 0] >= low - 1e-9) and np.all(piece[:, 0] <= high + 1e-9)
        expected = alpha_ramp_grid(ramp, (0.0, 1.0), np.asarray([0.5 * (low + high)]))
        assert scale == pytest.approx(float(expected[0]))
    # A cap polygon at the core end keeps the core-side band only.
    cap = np.asarray([[0.0, -1.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]])
    cap_bands = ramp_band_polygons(cap, np.zeros(3), np.asarray([1.0, 0.0, 0.0]), ramp)
    assert len(cap_bands) == 1
    assert cap_bands[0][1] == pytest.approx(scales[0])


def _vector_plan(scene, *, tip: float, group_opacity: float | None):
    atom_groups = None
    if group_opacity is not None:
        atom_groups = [
            {"id": "pb", "selector": {"elements": ["Pb"]}, "opacity": group_opacity}
        ]
    return prepare_render(
        scene,
        camera=_camera_for(scene),
        render={
            "width": 360,
            "height": 280,
            "backend": "cpu",
            "shading": "smooth",
            "show_cell": False,
            "show_axes": False,
            # Coarse meshes, as in the other vector tests: the Python BSP cost
            # grows with every sphere facet, and the ramp check needs only the stubs.
            "sphere_detail": (3, 6),
            "cylinder_sides": 8,
            "fade_periodic_bonds": True,
            "periodic_bond_opacity": tip,
        },
        atom_groups=atom_groups,
    )


def _split_primitives(plan):
    primitives = [p for viewport in plan.viewports for p in viewport.primitives]
    is_stub = [str(p.semantic_id).startswith("periodic_fade:") for p in primitives]
    stubs = [p for p, stub in zip(primitives, is_stub) if stub]
    others = [p for p, stub in zip(primitives, is_stub) if not stub]
    return stubs, others


def _expected_band_alphas(stub) -> list[float]:
    """Raster ramp (``alpha_ramp_grid``) at each vector band centre."""
    ramp = stub.metadata[PERIODIC_FADE_RAMP]
    centres = (np.arange(VECTOR_RAMP_BANDS) + 0.5) / VECTOR_RAMP_BANDS
    return [
        float(stub.rgba[3]) * float(value)
        for value in alpha_ramp_grid(ramp, (0.0, 1.0), centres)
    ]


def _matches_any(value: float, candidates) -> bool:
    return any(abs(value - other) <= OPACITY_TOLERANCE for other in candidates)


def _svg_fill_paths(svg: str) -> list[tuple[np.ndarray, float]]:
    """``(centroid_px, fill_opacity)`` of every translucent filled SVG path."""
    result = []
    for attributes in re.findall(r"<path\s([^>]*?)/?>", svg, flags=re.S):
        style = re.search(r'style="([^"]*)"', attributes)
        path = re.search(r'\bd="([^"]*)"', attributes)
        if style is None or path is None:
            continue
        opacity = re.search(r"fill-opacity:\s*([0-9.eE+-]+)", style.group(1))
        if opacity is None:
            continue
        numbers = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?(?:e-?\d+)?", path.group(1))]
        if len(numbers) < 6 or len(numbers) % 2:
            continue
        points = np.asarray(numbers, dtype=float).reshape(-1, 2)
        centroid = points.mean(axis=0) * VECTOR_DPI / POINTS_PER_INCH
        result.append((centroid, float(opacity.group(1))))
    return result


@pytest.mark.parametrize(
    "tip,group_opacity",
    [(0.0, None), (0.25, 0.3)],
    ids=["opaque-core", "group-0.30-tip-0.25"],
)
def test_svg_stub_fill_opacity_fades_along_stub_like_raster(tip, group_opacity):
    from mat_viewer.render.cpu.vector import render_vector

    scene = _scene(CHAIN)
    plan = _vector_plan(scene, tip=tip, group_opacity=group_opacity)
    stubs, others = _split_primitives(plan)
    assert stubs and all(PERIODIC_FADE_RAMP in p.metadata for p in stubs)
    base = 1.0 if group_opacity is None else group_opacity
    grouped: dict[str, list] = {}
    for stub in stubs:
        key = ":".join(str(stub.semantic_id).split(":")[:2])
        grouped.setdefault(key, []).append(stub)
    for pieces in grouped.values():
        pieces = sorted(pieces, key=lambda p: str(p.semantic_id))
        assert pieces[0].metadata[PERIODIC_FADE_RAMP][0] == pytest.approx(base)
        assert pieces[-1].metadata[PERIODIC_FADE_RAMP][1] == pytest.approx(base * tip)
    other_alphas = {float(p.rgba[3]) for p in others if float(p.rgba[3]) < 1.0}

    svg = render_vector(plan, format="svg", dpi=VECTOR_DPI).data.decode("utf-8")
    paths = [
        (centroid, opacity)
        for centroid, opacity in _svg_fill_paths(svg)
        if not _matches_any(opacity, other_alphas)
    ]
    assert paths, "stub bands were written fully opaque"

    expected = [alpha for stub in stubs for alpha in _expected_band_alphas(stub)]
    emitted = sorted({round(opacity, 4) for _centroid, opacity in paths})
    # Every emitted stub opacity is a raster ramp value; every band appears.
    assert all(_matches_any(value, expected) for value in emitted), emitted
    assert all(_matches_any(value, emitted) for value in expected)
    assert max(emitted) == pytest.approx(max(expected), abs=OPACITY_TOLERANCE)
    assert min(emitted) == pytest.approx(min(expected), abs=OPACITY_TOLERANCE)
    assert max(emitted) < base

    # Opacity decreases from the drawn core toward the outer tip.
    viewport = plan.viewports[0]
    transform = CameraTransform(viewport.camera, plan.width, plan.height)
    axes = []
    for stub in stubs:
        xy = transform.project_world(
            np.asarray(
                [stub.metadata["_raster_start"], stub.metadata["_raster_end"]],
                dtype=float,
            )
        ).xy
        axes.append((xy[0], xy[1]))
    by_stub: list[list[tuple[float, float]]] = [[] for _ in axes]
    for centroid, opacity in paths:
        distances = []
        for first, second in axes:
            vector = second - first
            t = float(np.clip((centroid - first) @ vector / (vector @ vector), 0.0, 1.0))
            distances.append((float(np.linalg.norm(first + t * vector - centroid)), t))
        nearest = int(np.argmin([d for d, _t in distances]))
        by_stub[nearest].append((distances[nearest][1], opacity))
    for samples in by_stub:
        assert len(samples) >= VECTOR_RAMP_BANDS
        along = np.asarray([t for t, _o in samples])
        opacity = np.asarray([o for _t, o in samples])
        assert float(np.corrcoef(along, opacity)[0, 1]) < -0.8
        core = opacity[along < 0.25]
        outer = opacity[along > 0.75]
        assert core.size and outer.size
        assert float(core.min()) > float(outer.max())


@pytest.mark.parametrize("tip,group_opacity", [(0.25, 0.3)])
def test_pdf_stub_fill_alphas_match_raster_ramp(tip, group_opacity):
    from mat_viewer.render.cpu.vector import render_vector

    scene = _scene(CHAIN)
    plan = _vector_plan(scene, tip=tip, group_opacity=group_opacity)
    stubs, others = _split_primitives(plan)
    assert stubs
    other_alphas = {float(p.rgba[3]) for p in others if float(p.rgba[3]) < 1.0}
    pdf = render_vector(plan, format="pdf", dpi=VECTOR_DPI).data
    assert pdf.startswith(b"%PDF")
    # Matplotlib writes one uncompressed ExtGState per distinct fill alpha.
    fill_alphas = {
        float(value) for value in re.findall(rb"/ca\s+([0-9.]+)", pdf)
    }
    stub_alphas = sorted(
        value
        for value in fill_alphas
        if value < 1.0 and not _matches_any(value, other_alphas)
    )
    expected = [alpha for stub in stubs for alpha in _expected_band_alphas(stub)]
    assert stub_alphas, "stub bands were written fully opaque"
    assert all(_matches_any(value, expected) for value in stub_alphas), stub_alphas
    assert all(_matches_any(value, stub_alphas) for value in expected)
    assert min(stub_alphas) == pytest.approx(min(expected), abs=OPACITY_TOLERANCE)
    assert max(stub_alphas) < group_opacity


def test_isolated_fade_cylinder_composites_one_visible_wall():
    """SVG/PDF must not stack the near and far walls of a fade cylinder.

    An isolated cylinder with constant opacity 0.30 is composited from the
    painter polygons that cover one front-wall sample. Two walls would give
    ``1-(1-0.30)**2 = 0.51``. The kept wall is the nearer one.
    """
    from matplotlib.path import Path

    from mat_viewer.render.contracts import CameraSpec, ViewportPlan
    from mat_viewer.render.cpu.vector import vector_scene
    from mat_viewer.render.periodic_fade_style import _fade_cylinder

    primitive = _fade_cylinder(
        "periodic_fade:isolated",
        (0.0, 0.0, 0.0),
        (4.0, 0.0, 0.0),
        0.45,
        "#336699",
        alpha=1.0,
        sides=8,
        metadata={"kind": "periodic_fade_stub"},
        ramp=(0.30, 0.30),
    )
    assert primitive.double_sided is False
    camera = CameraSpec(
        position=(2.0, 8.0, 0.0),
        target=(2.0, 0.0, 0.0),
        up=(0.0, 0.0, 1.0),
        projection="orthographic",
        ortho_scale=3.0,
        near=0.1,
        far=40.0,
    )
    viewport = ViewportPlan(
        semantic_id="main",
        camera=camera,
        primitives=(primitive,),
    )
    polygons, _lines = vector_scene(viewport, 240, 180, lighting="unlit")
    transform = CameraTransform(camera, 240, 180)
    axis_depth = float(transform.project_world(np.array([[2.0, 0.0, 0.0]])).depth[0])
    mid_xy = transform.project_world(np.array([[2.0, 0.0, 0.0]])).xy[0]

    def _contains(xy: np.ndarray, point: np.ndarray) -> bool:
        if len(xy) < 3:
            return False
        return bool(Path(np.asarray(xy, dtype=float)).contains_point(point, radius=1e-6))

    near = []
    for projected in polygons:
        centroid = np.mean(projected.xy, axis=0)
        if float(np.linalg.norm(centroid - mid_xy)) > 40.0:
            continue
        depth = float(np.mean(projected.depths))
        if depth < axis_depth:
            near.append((depth, centroid, projected))
    assert near, "no camera-facing fade polygon was painted"
    _depth, sample, front = min(near, key=lambda item: item[0])
    covering = [
        projected
        for projected in polygons
        if _contains(projected.xy, sample)
    ]
    assert covering
    composited = 0.0
    for projected in covering:
        alpha = float(projected.polygon.rgba[3])
        composited = alpha + composited * (1.0 - alpha)
    front_alpha = float(front.polygon.rgba[3])
    doubled = 1.0 - (1.0 - front_alpha) ** 2
    assert composited == pytest.approx(front_alpha, abs=0.02)
    assert composited == pytest.approx(0.30, abs=0.02)
    assert abs(composited - doubled) > 0.1
    assert float(np.mean(front.depths)) < axis_depth


# ── P1-2: cached Plotly stub traces follow every fade input ─────────


def _stub_summary(scene, style) -> list[tuple]:
    from mat_viewer.render.cache import _cached_atom_bond_meshes
    from mat_viewer.render.style.core import validate_style_schema
    from mat_viewer.scene.style import scene_style

    # Callers hand the cache a complete style: defaults merged, then validated.
    full_style = validate_style_schema(scene_style(scene, style))
    payload = _cached_atom_bond_meshes(scene, full_style, use_fast=False)
    summary = []
    for trace in payload["bond_dicts"]:
        meta = trace.get("meta") or {}
        if meta.get("kind") != "periodic_fade_stub":
            continue
        summary.append(
            (
                str(trace.get("color")),
                round(float(trace.get("opacity")), 6),
                bool(meta.get("mv_minor", False)),
                tuple(np.round(np.asarray(trace["x"], dtype=float), 4).tolist()),
                tuple(np.round(np.asarray(trace["y"], dtype=float), 4).tolist()),
                tuple(np.round(np.asarray(trace["z"], dtype=float), 4).tolist()),
            )
        )
    return sorted(summary)


def _assert_cached_matches_fresh(make_scene, styles):
    cached_scene = make_scene()
    results = []
    for style in styles:
        cached = _stub_summary(cached_scene, style)
        fresh = _stub_summary(make_scene(), style)
        assert cached == fresh, style
        results.append(fresh)
    return results


def _zn_group_style(opacity: float) -> dict:
    return {
        "fade_periodic_bonds": True,
        "periodic_bond_opacity": 0.0,
        "atom_groups": [
            {"id": "zn", "selector": {"elements": ["Zn"]}, "opacity": opacity}
        ],
    }


def test_cached_stub_traces_follow_endpoint_atom_group_opacity():
    """Endpoint opacity 1 -> 0 -> 0.5 through one cache equals fresh renders."""
    opaque, hidden, half = _assert_cached_matches_fresh(
        lambda: _scene(MOF),
        [_zn_group_style(1.0), _zn_group_style(0.0), _zn_group_style(0.5)],
    )
    assert opaque
    assert hidden == []
    assert half
    assert max(item[1] for item in half) <= 0.5 + 1e-9


def test_cached_stub_traces_follow_tip_opacity():
    styles = [
        {"fade_periodic_bonds": True, "periodic_bond_opacity": value}
        for value in (1.0, 0.0, 0.4)
    ]
    full, faded, partial = _assert_cached_matches_fresh(lambda: _scene(MOF), styles)
    assert {item[1] for item in full} == {1.0}
    assert min(item[1] for item in faded) < min(item[1] for item in partial)


def test_cached_stub_traces_follow_minor_opacity():
    def minor_zn_scene():
        scene = _scene(MOF)
        for atom in scene["draw_atoms"]:
            atom["is_minor"] = atom.get("elem") == "Zn"
        return scene

    styles = [
        {
            "fade_periodic_bonds": True,
            "disorder": "opacity",
            "minor_opacity": value,
        }
        for value in (1.0, 0.2, 0.6)
    ]
    _assert_cached_matches_fresh(minor_zn_scene, styles)


def test_fade_cache_key_is_empty_when_fade_is_off():
    from mat_viewer.render.periodic_fade_cache import periodic_fade_cache_key

    # The fade is on by default, so "off" must be requested explicitly.
    assert periodic_fade_cache_key(
        {"fade_periodic_bonds": False, "periodic_bond_opacity": 0.3}
    ) == ()
    assert periodic_fade_cache_key({"periodic_bond_opacity": 0.3}) != ()
    assert periodic_fade_cache_key({"periodic_bond_opacity": 0.3}) == periodic_fade_cache_key(
        {"fade_periodic_bonds": True, "periodic_bond_opacity": 0.3}
    )
    on = periodic_fade_cache_key({"fade_periodic_bonds": True})
    assert on != periodic_fade_cache_key(
        {"fade_periodic_bonds": True, "periodic_bond_opacity": 0.5}
    )
    assert on != periodic_fade_cache_key(
        {"fade_periodic_bonds": True, "atom_groups": [{"id": "g", "opacity": 0.0}]}
    )


def test_fade_cache_key_is_empty_for_scenes_that_cannot_draw_stubs():
    from mat_viewer.loader import build_empty_bundle
    from mat_viewer.render.periodic_fade_cache import periodic_fade_cache_key

    style = {"fade_periodic_bonds": True, "minor_opacity": 0.3}
    finite = build_empty_bundle().scene
    assert periodic_fade_cache_key(style, finite) == ()
    framework = _scene(MOF)
    assert periodic_fade_cache_key(style, framework) == periodic_fade_cache_key(style)
    assert periodic_fade_cache_key(style, framework) != ()
