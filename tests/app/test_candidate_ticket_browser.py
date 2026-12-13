"""Browser proof that a late comparison ticket cannot replace a newer one."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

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
def test_candidate_callback_tickets_interleave_in_the_browser(tmp_path, monkeypatch):
    node = shutil.which("node")
    chrome = os.environ.get("CHROME_BIN") or _chrome()
    playwright_root = Path("/tmp/pw/node_modules")
    if playwright_root.is_dir():
        monkeypatch.setenv(
            "NODE_PATH",
            os.pathsep.join(
                [str(playwright_root), os.environ.get("NODE_PATH", "")]
            ).rstrip(os.pathsep),
        )
    playwright = os.environ.get("PLAYWRIGHT_MODULE") or (
        node and _playwright_module(node)
    )
    if not (node and chrome and playwright):
        _unavailable("candidate ticket interleaving requires Node, Chrome, and Playwright")
    monkeypatch.setenv("MATTERVIS_PREWARM", "0")
    from mat_viewer.app import callbacks_candidates

    holding = tmp_path / "comparison-holding"
    real = callbacks_candidates.candidate_pair
    calls = {"n": 0}

    def gated(session, result, reference, selected, cancelled):
        calls["n"] += 1
        if calls["n"] == 1:
            holding.write_text(str(selected), encoding="utf-8")
            deadline = time.time() + 45
            while time.time() < deadline:
                if cancelled():
                    raise RuntimeError("cancelled")
                time.sleep(0.05)
            raise TimeoutError("second comparison did not cancel the first ticket")
        return real(session, result, reference, selected, cancelled)

    monkeypatch.setattr(callbacks_candidates, "candidate_pair", gated)
    here = Path(__file__).resolve().parent
    source = here.parent / "fixtures" / "synthetic_disordered_cation.cif"
    initial_scene = here.parent / "fixtures" / "structures" / "synthetic_nacl.cif"
    app = start_mattervis(str(tmp_path), [str(initial_scene)])
    try:
        result = subprocess.run(
            [
                node,
                str(here / "candidate_ticket_browser.js"),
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
        assert result.returncode == 0, result.stdout + result.stderr
        report = json.loads((tmp_path / "ticket-browser.json").read_text(encoding="utf-8"))
        slots = getattr(app.app.crystal_backend, "_comparison_slots", None) or {}
        matching = [
            slot for slot in slots.values()
            if isinstance(slot, dict) and (slot.get("key") or [None, None, None])[2] == report["secondId"]
        ]
        assert matching, slots
        assert int(matching[0]["generation"]) >= 2
        assert report["shown"] == report["secondFingerprint"]
        assert calls["n"] >= 2
    finally:
        app.stop()
