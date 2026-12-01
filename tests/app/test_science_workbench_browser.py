"""Exercise the scientific controls and an independent agent in a real browser."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from zipfile import ZipFile

import pytest

from tests.app.real_app_server import start_mattervis
from tests.app.test_camera_browser_regression import _chrome, _playwright_module, _unavailable


pytestmark = [pytest.mark.browser, pytest.mark.timeout(240),
              pytest.mark.filterwarnings("ignore::ResourceWarning"),
              pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")]
HERE = Path(__file__).resolve().parent


@pytest.mark.parametrize("mode,fixture,capability", [
    ("core", "structures/synthetic_nacl.cif", "build_supercell"),
    ("contacts", "scientific_contacts.cif", "interactions"),
    ("network", "scientific_polyhedron_network.cif", "polyhedron_network"),
])
def test_scientific_result_drawer(tmp_path, monkeypatch, mode, fixture, capability):
    from mat_viewer.workbench.registry import capabilities
    if capability not in capabilities():
        pytest.skip(f"the {capability} work package is not present on this branch")
    node = shutil.which("node")
    chrome = os.environ.get("CHROME_BIN") or _chrome()
    playwright = os.environ.get("PLAYWRIGHT_MODULE") or (node and _playwright_module(node))
    if not (node and chrome and playwright):
        _unavailable("scientific workbench browser test requires Chrome, Node and Playwright")
    monkeypatch.setenv("MATTERVIS_PREWARM", "0")
    source = HERE.parent / "fixtures" / fixture
    app = start_mattervis(str(tmp_path), [str(source)])
    try:
        result = subprocess.run([node, str(HERE / "science_workbench_browser.js"), playwright, chrome,
                                 app.url, str(tmp_path), mode], capture_output=True, text=True,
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
    finally:
        try:
            if os.environ.get("CI"):
                dest = HERE.parents[1] / "browser-artifacts" / ("science-" + mode)
                dest.mkdir(parents=True, exist_ok=True)
                for file in (*tmp_path.glob("*.png"), *tmp_path.glob("*.zip")):
                    shutil.copyfile(file, dest / file.name)
        finally:
            app.stop()
