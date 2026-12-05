"""Verify construction-specific controls when the scientific result drawer is installed."""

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
ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures"


def test_upload_periodic_graph_and_select_an_ordered_state(tmp_path, monkeypatch):
    if not (ROOT / "frontend" / "assets" / "science_workbench.js").exists():
        pytest.skip("the scientific result drawer is supplied by the GUI work package")
    from molcrys_kit.cli.periodic_chain_cmd import load_chain_request
    from molcrys_kit.io import write_periodic_bundle
    from molcrys_kit.operations import build_periodic_chains

    config, templates, rules, spec = load_chain_request(FIXTURES / "scientific_chain_winding.json")
    native = build_periodic_chains(templates, rules, config["cell"], config["pbc"], spec)
    structure, sidecar = write_periodic_bundle(native, tmp_path)
    node = shutil.which("node")
    chrome = os.environ.get("CHROME_BIN") or _chrome()
    playwright = os.environ.get("PLAYWRIGHT_MODULE") or (node and _playwright_module(node))
    if not (node and chrome and playwright):
        _unavailable("the native graph browser test requires Chrome, Node and Playwright")
    monkeypatch.setenv("MATTERVIS_PREWARM", "0")
    app = start_mattervis(str(tmp_path), [str(FIXTURES / "structures" / "synthetic_nacl.cif")])
    try:
        result = subprocess.run(
            [node, str(Path(__file__).with_suffix(".js").with_name("scientific_construction_browser.js")),
             playwright, chrome, app.url, str(tmp_path), str(FIXTURES / "scientific_forward_poses.json")],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=210,
        )
        assert result.returncode == 0, result.stderr
        with ZipFile(tmp_path / "checked.zip") as archive:
            report = json.loads(archive.read("manifest.json"))
            assert archive.read(report["data"]["projection_member"]) == structure.read_bytes()
            assert archive.read(report["data"]["sidecar_member"]) == sidecar.read_bytes()
    finally:
        try:
            if os.environ.get("CI"):
                directory = ROOT / "browser-artifacts" / "advanced-construction"
                directory.mkdir(parents=True, exist_ok=True)
                for file in (*tmp_path.glob("*.png"), *tmp_path.glob("*.zip"), *tmp_path.glob("science-failure.json")):
                    shutil.copyfile(file, directory / file.name)
        finally:
            app.stop()
