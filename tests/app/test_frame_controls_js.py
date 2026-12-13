"""Executable contract for the source-frame playback controller."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CONTROLLER = ROOT / "frontend" / "assets" / "frame_controls.js"


def test_controller_throttles_playback_and_never_plays_documents():
    node = shutil.which("node")
    if not node:
        pytest.skip("node required for browser controller contracts")
    result = subprocess.run(
        [node, str(ROOT / "tests/app/frame_controls_contract.js"), str(CONTROLLER)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_controller_leaves_camera_figure_and_poll_fence_alone():
    source = CONTROLLER.read_text(encoding="utf-8")
    for owned_elsewhere in (
        "Plotly.",
        "relayout",
        "camera-state-store",
        "set_props",
        "fetch(",
        "__mvUiEpoch",
        "__mvUnackedEpoch",
    ):
        assert owned_elsewhere not in source
