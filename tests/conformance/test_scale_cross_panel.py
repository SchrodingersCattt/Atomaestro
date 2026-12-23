"""Linked panels share one px/A scale (issue #427, cross-panel scale).

Two panels show the same pair: one in a 1.5 A cell with two sites, one in
a 3 A cell with four. Each plan is fitted on its own, then linked with the
public ``uniform_camera`` (the backend-neutral counterpart of
``uniform_viewport``), rendered, and measured. Linked panels must show
the pair with the same separation and atom diameter in logical pixels,
before and after a linked zoom, whatever their pixel sizes.
"""

from __future__ import annotations

from dataclasses import replace
import math

import pytest

from tests.conformance import adapters
from tests.conformance.fixtures import PANEL_LARGE, PANEL_SMALL
from tests.conformance.harness import record, recorder
from tests.conformance.ledger import marks_for
from tests.conformance.measure import measure_raster

CHECK = "cross_panel"
# (case id, small panel frame, large panel frame, linked zoom factor)
PANEL_CASES = {
    "linked_same_size": ((200, 160), (200, 160), 1.0),
    "linked_different_size": ((200, 160), (320, 256), 1.0),
    "linked_zoom_different_size": ((200, 160), (320, 256), 2.0),
}
RENDERERS = ("cpu_raster", "matplotlib")


def test_panel_cases_are_known_to_the_ledger_check():
    from tests.conformance.harness import EXTRA_COMBINATIONS

    assert {(r, c) for r, c, _ in EXTRA_COMBINATIONS} == {(r, c) for r in RENDERERS for c in PANEL_CASES}


def _fitted_plan(fixture, frame):
    from mat_viewer.render.planning import prepare_render

    return prepare_render(
        adapters.plan_scene(fixture),
        render={
            "representation": "ball_stick",
            "width": frame[0],
            "height": frame[1],
            "show_cell": False,
            "bond_radius": fixture.bond_radius,
            "sphere_detail": adapters.SPHERE_DETAIL,
            "cylinder_sides": adapters.CYLINDER_SIDES,
            "fade_periodic_bonds": False,
        },
    )


def _render(renderer: str, plan):
    if renderer == "cpu_raster":
        from mat_viewer.render.cpu import render

        data = render(plan, format="png").data
    else:
        from mat_viewer.render.matplotlib import render

        data = render(plan).data
    image = adapters._decode_png(data)
    return measure_raster(
        image,
        sampling=image.shape[1] / plan.width,
        abs_tolerance_px=adapters.RASTER_TOLERANCE_PX,
        cell_mask=None,
    )


def linked_measurements(renderer: str, case_id: str):
    from mat_viewer.renderer import uniform_camera

    small_frame, large_frame, zoom = PANEL_CASES[case_id]
    plans = [_fitted_plan(PANEL_SMALL, small_frame), _fitted_plan(PANEL_LARGE, large_frame)]
    cameras = uniform_camera(plans, direction=(0.0, 0.0, 1.0), up=(0.0, 1.0, 0.0))
    linked = []
    for plan, camera in zip(plans, cameras):
        camera = replace(camera, ortho_scale=camera.ortho_scale / zoom)
        viewport = replace(plan.viewports[0], camera=camera)
        linked.append(replace(plan, viewports=(viewport,)))
    return [_render(renderer, plan) for plan in linked]


@pytest.mark.parametrize(
    ("renderer", "case_id"),
    [
        pytest.param(renderer, case_id, id=f"{renderer}-{case_id}", marks=marks_for(renderer, case_id, CHECK))
        for renderer in RENDERERS
        for case_id in PANEL_CASES
    ],
)
def test_linked_panels_share_one_scale(renderer, case_id, request):
    small, large = linked_measurements(renderer, case_id)
    scale_small = small.separation_px / PANEL_SMALL.separation
    scale_large = large.separation_px / PANEL_LARGE.separation
    # Each separation is within the raster tolerance; the difference of two
    # is within twice that, expressed here per angstrom.
    tolerance = 2.0 * adapters.RASTER_TOLERANCE_PX / PANEL_SMALL.separation
    record(
        recorder(request), renderer, case_id, CHECK,
        {
            "ok": abs(scale_small - scale_large) <= tolerance,
            "measured": scale_large,
            "expected": scale_small,
            "tolerance": tolerance,
            "detail": "px/A of the larger panel vs the smaller one",
            "panels": [small.as_dict(), large.as_dict()],
        },
    )
    assert math.isfinite(scale_small) and scale_small > 0.0
    assert abs(scale_small - scale_large) <= tolerance, (
        f"{renderer} {case_id}: linked panels show {scale_small:.2f} and {scale_large:.2f} px/A"
    )
    for panel in (small, large):
        diameter = panel.atom_diameter_px[0]
        scale = panel.separation_px / PANEL_SMALL.separation
        assert abs(diameter - 2.0 * PANEL_SMALL.atom_radius * scale) <= 2.0 * adapters.RASTER_TOLERANCE_PX
