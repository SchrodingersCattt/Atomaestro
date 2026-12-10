"""The JS contract job fails closed when Node is missing."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import pytest


ROOT = Path(__file__).resolve().parents[2]


def test_missing_node_fails_the_session_and_a_workstation_may_skip():
    if os.environ.get("MATTERVIS_NODE_GATE_CHILD") == "1":
        pytest.skip("Node.js is needed to execute the frontend regression")
    env = os.environ.copy()
    # An empty directory, not a fixed prefix. Node may be installed in
    # /usr/bin, so stripping only the usual extra locations is not enough.
    with TemporaryDirectory() as empty_path:
        _assert_node_gate(env, empty_path)


def _assert_node_gate(env: dict[str, str], empty_path: str) -> None:
    env["PATH"] = empty_path
    env["MATTERVIS_NODE_GATE_CHILD"] = "1"
    env["MATTERVIS_REQUIRE_NODE"] = "1"
    required = subprocess.run(
        [sys.executable, "-m", "pytest", str(Path(__file__)), "-q", "--tb=line", "-p", "no:cacheprovider"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    report = required.stdout + required.stderr
    assert required.returncode != 0, report
    assert "node is not on PATH" in report

    env.pop("MATTERVIS_REQUIRE_NODE")
    optional = subprocess.run(
        [sys.executable, "-m", "pytest", str(Path(__file__)), "-q", "--tb=line", "-p", "no:cacheprovider"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    report = optional.stdout + optional.stderr
    assert optional.returncode == 0, report
    assert "skipped" in report
