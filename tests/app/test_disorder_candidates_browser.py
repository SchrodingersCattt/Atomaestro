"""Run one scientific revision through a browser and an independent REST generation."""

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from zipfile import ZipFile

import pytest

from tests.app.real_app_server import start_mattervis
from tests.app.test_camera_browser_regression import (
    _chrome,
    _playwright_module,
    _unavailable,
)


@pytest.mark.browser
@pytest.mark.timeout(240)
@pytest.mark.filterwarnings("ignore:Structure contains disorder:UserWarning")
@pytest.mark.filterwarnings("ignore::ResourceWarning")
@pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")
def test_upload_compare_cancel_commit_and_download(tmp_path, monkeypatch):
    node = shutil.which("node")
    chrome = os.environ.get("CHROME_BIN") or _chrome()
    playwright = os.environ.get("PLAYWRIGHT_MODULE") or (
        node and _playwright_module(node)
    )
    if not (node and chrome and playwright):
        _unavailable("candidate comparison requires Node, Chrome, and Playwright")
    monkeypatch.setenv("MATTERVIS_PREWARM", "0")
    here = Path(__file__).resolve().parent
    source = here.parent / "fixtures" / "synthetic_disordered_cation.cif"
    initial_scene = here.parent / "fixtures" / "structures" / "synthetic_nacl.cif"
    app = start_mattervis(str(tmp_path), [str(initial_scene)])
    try:
        result = subprocess.run(
            [
                node,
                str(here / "disorder_candidates_browser.js"),
                playwright,
                chrome,
                app.url,
                str(source),
                str(tmp_path),
            ],
            capture_output=True,
            text=True,
            timeout=210,
        )
        assert result.returncode == 0, result.stderr
        expected = json.loads((tmp_path / "expected.json").read_text(encoding="utf-8"))
        with ZipFile(tmp_path / "revision.zip") as archive:
            cif = archive.read("structure.cif")
            provenance = json.loads(archive.read("provenance.json"))
        assert cif == expected["cif"].encode("utf-8")
        assert provenance == expected["provenance"]
        assert provenance["cif_sha256"] == hashlib.sha256(cif).hexdigest()
        assert (
            provenance["source_sha256"]
            == hashlib.sha256(source.read_bytes()).hexdigest()
        )
    finally:
        try:
            if os.environ.get("CI"):
                evidence = here.parents[1] / "browser-artifacts" / "disorder-candidates"
                evidence.mkdir(parents=True, exist_ok=True)
                for name in ("comparison.png", "failure.png", "revision.zip"):
                    if (tmp_path / name).is_file():
                        shutil.copyfile(tmp_path / name, evidence / name)
        finally:
            app.stop()
