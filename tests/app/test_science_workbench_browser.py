"""Exercise the scientific controls and an independent agent in a real browser."""

import hashlib
import json
import os
from io import BytesIO
from pathlib import Path
import shutil
import subprocess
from zipfile import ZipFile

import pytest
import numpy as np
from PIL import Image

from tests.app.real_app_server import start_mattervis
from tests.app.test_camera_browser_regression import _chrome, _playwright_module, _unavailable


pytestmark = [pytest.mark.browser, pytest.mark.timeout(240),
              pytest.mark.filterwarnings("ignore::ResourceWarning"),
              pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")]
HERE = Path(__file__).resolve().parent


@pytest.mark.parametrize("mode,fixtures,capability", [
    ("core", ["structures/synthetic_nacl.cif"], "build_supercell"),
    ("contacts", ["scientific_contacts.cif"], "interactions"),
    ("network", ["scientific_polyhedron_network.cif"], "polyhedron_network"),
    ("surface", ["scientific_construction.cif"], "surface_terminations"),
    ("cf0", ["scientific_cf0_parent.cif", "scientific_cf0_replacement.cif"], "apply_chemical_edit"),
    ("path", ["scientific_path_start.cif", "scientific_path_end.cif"], "interpolate_crystal"),
    ("replicas", ["synthetic_disordered_cation.cif"], "assemble_replica_supercell"),
    ("bundle", ["structures/synthetic_nacl.cif"], "build_periodic_chains"),
    ("statistical", ["structures/synthetic_nacl.cif"], "construct_statistical_disorder"),
    ("io", ["scientific_io.cif"], "scientific_io"),
    ("molecule", ["scientific_wrapped_water.cif"], "materialize_selection"),
    ("highlight", ["scientific_contacts.cif"], "chemistry"),
])
@pytest.mark.filterwarnings("ignore:Structure contains disorder:UserWarning")
def test_scientific_result_drawer(tmp_path, monkeypatch, mode, fixtures, capability):
    from mat_viewer.workbench.registry import capabilities
    if capability not in capabilities():
        pytest.skip(f"the {capability} work package is not present on this branch")
    node = shutil.which("node")
    chrome = os.environ.get("CHROME_BIN") or _chrome()
    playwright = os.environ.get("PLAYWRIGHT_MODULE") or (node and _playwright_module(node))
    if not (node and chrome and playwright):
        _unavailable("scientific workbench browser test requires Chrome, Node and Playwright")
    monkeypatch.setenv("MATTERVIS_PREWARM", "0")
    fixture_dir = HERE.parent / "fixtures"
    app = start_mattervis(str(tmp_path), [str(fixture_dir / file) for file in fixtures])
    try:
        result = subprocess.run([node, str(HERE / "science_workbench_browser.js"), playwright, chrome,
                                 app.url, str(tmp_path), mode, str(fixture_dir)], capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=210)
        (tmp_path / "node-stderr.txt").write_text(result.stderr, encoding="utf-8")
        assert result.returncode == 0, result.stderr
        if mode in {"core", "contacts"}:
            name = "comparison.zip" if mode == "core" else "contact-figure.zip"
            with ZipFile(tmp_path / name) as package:
                manifest = json.loads(package.read("manifest.json"))
                recipe = json.loads(package.read("view.json"))
                assert recipe["artifact_id"] == manifest["artifact_id"]
                for member, checksum in recipe["sha256"].items():
                    assert hashlib.sha256(package.read(member)).hexdigest() == checksum
        if mode == "core":
            with ZipFile(tmp_path / "report.zip") as package:
                assert json.loads(package.read("manifest.json"))["capability"] == "composition"
        if mode in {"contacts", "network"}:
            file = "contact-figure.zip" if mode == "contacts" else "network-detail.zip"
            with ZipFile(tmp_path / file) as package:
                recipe = json.loads(package.read("view.json"))
                record = recipe["contact"]
                assert record["endpoints"][0]["image"] != record["endpoints"][1]["image"]
                xy = np.asarray(record["endpoint_pixels"])
                assert np.all(xy > 0) and np.all(xy < record["viewport_pixels"])
                assert np.linalg.norm(xy[0] - xy[1]) > 50
                pixels = np.asarray(Image.open(BytesIO(package.read("panel-1.png"))).convert("RGB")).astype(int)
                teal = np.max(np.abs(pixels - [0, 127, 120]), axis=2) <= 5
                assert np.count_nonzero(teal) > 30, "selected contact must be visible between its reported image endpoints"
            name = "contact-svg.zip" if mode == "contacts" else "network-pdf.zip"
            with ZipFile(tmp_path / name) as package:
                if mode == "contacts":
                    svg = package.read("panel-1.svg")
                    assert b"<path" in svg and b"<image" not in svg
                else:
                    pdf = package.read("panel-1.pdf")
                    assert pdf.startswith(b"%PDF") and b"/Subtype /Image" not in pdf
        if mode == "path":
            with ZipFile(tmp_path / "path-animation.zip") as package:
                image = Image.open(BytesIO(package.read("path.gif")))
                assert image.n_frames == 5
                recipe = json.loads(package.read("view.json"))
                assert [f["lambda"] for f in recipe["frames"]] == [0, .25, .5, .75, 1]
                assert recipe["view_mode"] == ("motion" if all(f.get("bounds_A") for f in recipe["frames"]) else "cell")
                assert recipe["sha256"]["path.gif"] == hashlib.sha256(package.read("path.gif")).hexdigest()
            with ZipFile(tmp_path / "path.zip") as package:
                assert "path.extxyz" in package.namelist()
    finally:
        try:
            if os.environ.get("CI"):
                dest = HERE.parents[1] / "browser-artifacts" / ("science-" + mode)
                dest.mkdir(parents=True, exist_ok=True)
                for file in (*tmp_path.glob("*.png"), *tmp_path.glob("*.zip")):
                    shutil.copyfile(file, dest / file.name)
        finally:
            app.stop()
