"""Selector dropdown checks read the selected options, not container text."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = Path(__file__).resolve().parent / "selector_dropdown_contract.js"


def test_selector_assertions_reject_text_and_accept_selected_options() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed to execute the frontend regression")
    result = subprocess.run(
        [node, str(CONTRACT)],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
        cwd=str(ROOT),
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "selector assertion contract ok" in result.stdout
