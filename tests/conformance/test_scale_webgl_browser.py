"""Physical-scale conformance: standalone and embedded WebGL viewer.

``webgl_html`` writes the same document that ``/viewer.html`` serves and
that embeds as ``<crystal-gl>``. Headless Chrome loads it at device pixel
ratio 1 and 2; the WebGL canvas is screenshotted with the screen-sized
annotation layer hidden and measured like the CPU raster.

The viewer has no way to request a px/A scale. The suite measures its
fitted scale from the drawn separation, then sets each requested scale
with the viewer's own wheel zoom, as a user would. The separation check
then verifies that zoom is linear and exact; the size checks are where
the viewer is wrong: its model carries no radius, and crystal_gl.js
draws hard-coded radii (see the ledger).
"""

from __future__ import annotations

from dataclasses import replace
import json
import math
import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from tests.app.test_camera_browser_regression import _chrome, _playwright_module, _unavailable
from tests.conformance import adapters
from tests.conformance.fixtures import CANONICAL, CASES_BY_ID
from tests.conformance.harness import matrix_params, record, recorder, run_check
from tests.conformance.measure import measure_raster

pytestmark = [
    pytest.mark.browser,
    pytest.mark.filterwarnings("ignore::ResourceWarning"),
]

BACKEND = "webgl"
ROOT = Path(__file__).resolve().parents[2]
RUNNER = Path(__file__).with_name("webgl_scale_browser.js")
# Atom B is green here: crystal_gl.js draws the cell in a fixed grey-blue
# that the classifier can read as blue.
ATOM_B_WEBGL = "#00ff00"
# The viewer's zoom is clamped to 0.08x..50x of its fit (crystal_gl.js).
ZOOM_LIMITS = (0.08, 50.0)
# Largest accepted log-ratio between the zoom the viewer reached and the
# zoom requested (5 %); smaller gaps are normalised away in _measure_step.
ZOOM_REACH_TOLERANCE = 0.05


def _model() -> dict:
    sites = [list(site) for site in CANONICAL.sites]
    return {
        "edges": [],
        "name": "scale pair",
        "id": "pair",
        "atoms": [
            [*sites[0], adapters.ATOM_A_COLOR, "C", "A1", None],
            [*sites[1], ATOM_B_WEBGL, "C", "B1", None],
        ],
        "bonds": [[*sites[0], *sites[1], 0, 1]],
        "cell": CANONICAL.cell_matrix.tolist(),
        "camera": {
            "eye": {"x": 0.0, "y": 0.0, "z": 1.0},
            "center": {"x": 0.0, "y": 0.0, "z": 0.0},
            "up": {"x": 0.0, "y": 1.0, "z": 0.0},
            "projection": {"type": "orthographic"},
        },
        "box": True,
        "hydrogen": False,
        "ellipsoids": False,
    }


def _measure(path: str, dpr: int):
    from PIL import Image

    image = np.asarray(Image.open(path).convert("RGB"))
    return measure_raster(
        image,
        sampling=float(dpr),
        abs_tolerance_px=adapters.RASTER_TOLERANCE_PX,
        tolerance_reason="coverage threshold: each edge within 1 px",
        atom_masks=("red", "green"),
        cell_mask=("blue", "grey"),
    )


def _run(node, playwright, chrome, html: Path, out: Path, dpr: int, steps: list[dict]) -> dict:
    env = {**os.environ, "NODE_PATH": str(ROOT / "node_modules")}
    result = subprocess.run(
        [node, str(RUNNER), playwright, chrome, str(html), str(out), str(dpr), json.dumps(steps)],
        capture_output=True, text=True, timeout=120, check=False, cwd=str(ROOT), env=env,
    )
    if result.returncode != 0:
        pytest.fail(f"WebGL scale runner failed (dpr {dpr}):\n{result.stdout}\n{result.stderr}")
    return json.loads(result.stdout)


def _measure_step(step: dict, dpr: int):
    """Measure one screenshot, normalised to the zoom that was requested.

    The runner reports the zoom the viewer reached (from the wheel deltas
    the page received and crystal_gl.js's zoom formula). When Chrome
    rounds a synthetic wheel delta the two differ slightly; lengths are
    scaled by requested/reached so the comparison is at the requested
    scale. A gap above ``ZOOM_REACH_TOLERANCE`` fails instead.
    """
    measurement = _measure(step["path"], dpr)
    factor = float(step["requested"]) / float(step["zoom"])
    assert abs(math.log(factor)) <= ZOOM_REACH_TOLERANCE, (
        f"{step['name']}: viewer zoom {step['zoom']:.4f} is too far from {step['requested']:.4f}"
    )

    def scaled(value):
        return None if value is None else value * factor

    return replace(
        measurement,
        separation_px=scaled(measurement.separation_px),
        atom_diameter_px=tuple(scaled(v) for v in measurement.atom_diameter_px),
        bond_width_px=scaled(measurement.bond_width_px),
        cell_edge_px=scaled(measurement.cell_edge_px),
        notes=(*measurement.notes, f"zoom reached {step['zoom']:.5f} for {step['requested']:.5f}"),
    )


def _webgl_measurements(tmp_path_factory) -> dict:
    node = shutil.which("node")
    chrome = _chrome()
    playwright = _playwright_module(node) if node else None
    if not node or not chrome or not playwright:
        _unavailable("WebGL scale conformance needs node, Chrome/Chromium, and Playwright")
    from mat_viewer.render.webgl import webgl_html

    out = tmp_path_factory.mktemp("webgl-scale")
    html = out / "viewer.html"
    html.write_text(webgl_html([_model()], "pair"), encoding="utf-8")
    fit = _run(node, playwright, chrome, html, out, 1, [{"name": "fit"}])
    fit_scale = _measure(fit["steps"][0]["path"], 1).separation_px / CANONICAL.separation

    def zoom_for(case_id: str) -> float:
        zoom = CASES_BY_ID[case_id].px_per_angstrom / fit_scale
        assert ZOOM_LIMITS[0] <= zoom <= ZOOM_LIMITS[1], f"{case_id} needs zoom {zoom:.3f} outside the viewer limits"
        return zoom

    steps = [
        {"name": "base_40", "zoom": zoom_for("base_40")},
        {"name": "zoom_in_80", "zoom": zoom_for("zoom_in_80")},
        {"name": "zoom_out_20", "zoom": zoom_for("zoom_out_20")},
        {"name": "reset_40", "reset": True, "zoom": zoom_for("reset_40")},
    ]
    measured = {}
    for step in _run(node, playwright, chrome, html, out, 1, steps)["steps"]:
        measured[step["name"]] = _measure_step(step, 1)
    # The 2x run reuses the zoom derived from the 1x fit: if the device
    # pixel ratio changed the viewer's px/A, export2_40 shows it.
    hi_dpi = _run(
        node, playwright, chrome, html, out, 2,
        [{"name": "fit"}, {"name": "export2_40", "zoom": zoom_for("export2_40")}],
    )["steps"]
    fit_2x = _measure(hi_dpi[0]["path"], 2).separation_px / CANONICAL.separation
    export = _measure_step(hi_dpi[1], 2)
    measured["export2_40"] = replace(
        export, notes=(*export.notes, f"fit px/A at DPR 1: {fit_scale:.2f}, at DPR 2: {fit_2x:.2f}")
    )
    # Shown with the first failing test's captured output in CI logs.
    print(f"webgl fit: {fit_scale:.3f} px/A at DPR 1, {fit_2x:.3f} px/A at DPR 2")
    return {"fit_px_per_angstrom": fit_scale, "cases": measured}


_RESULT: dict = {}


@pytest.fixture(scope="module")
def webgl_measurements(tmp_path_factory):
    # A failing module fixture is re-run for every test; the browser runs
    # take minutes, so the first outcome (result or failure) is kept.
    if "value" not in _RESULT and "error" not in _RESULT:
        try:
            _RESULT["value"] = _webgl_measurements(tmp_path_factory)
        except pytest.skip.Exception:
            raise
        except BaseException as exc:  # noqa: BLE001 - re-raised as a test failure below
            _RESULT["error"] = f"{type(exc).__name__}: {exc}"
    if "error" in _RESULT:
        pytest.fail(f"WebGL measurement failed: {_RESULT['error']}")
    return _RESULT["value"]


@pytest.mark.parametrize(("case_id", "check"), matrix_params(BACKEND))
def test_physical_scale(case_id, check, request, webgl_measurements):
    measurements = webgl_measurements["cases"]
    if check in ("atom_diameter", "bond_width"):
        # The model has no radius field: the requested 0.4 A atom and
        # 0.1 A bond cannot be passed to the viewer at all.
        measurement = measurements[case_id]
        value = measurement.atom_diameter_px[0] if check == "atom_diameter" else measurement.bond_width_px
        record(recorder(request), BACKEND, case_id, check, {
            "ok": False, "measured": value, "not_measurable": "viewer model has no radius field",
        })
        pytest.fail(f"webgl {case_id} {check}: the requested radius cannot be passed; drew {value:.2f} px")
    run_check(BACKEND, case_id, check, recorder(request), measurer=lambda _backend, case: measurements[case])
