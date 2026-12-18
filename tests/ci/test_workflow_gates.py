"""CI steps that a green badge depends on stay fail-closed."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")


def _job(name: str) -> str:
    body = CI.split(f"\n  {name}:\n", 1)[1]
    following = re.search(r"\n  [A-Za-z0-9_-]+:\n", body)
    return body[: following.start()] if following else body


def _step(job: str, name: str) -> str:
    body = job.split(f"- name: {name}\n", 1)[1]
    following = body.find("\n      - name: ")
    return body if following < 0 else body[:following]


def test_camera_job_requires_the_kaleido_capability_and_its_execution():
    camera = _job("camera-webgl")
    browser = _step(camera, "Run orthographic, perspective, and reset browser regression")
    assert "tests/render/test_kaleido_capability.py" in browser
    # Without the capability gate a missing Kaleido is a green skip.
    assert 'MATTERVIS_REQUIRE_CAPABILITY: "1"' in browser
    assert 'MATTERVIS_REQUIRE_KALEIDO_WRITE: "1"' in browser
    gate = _step(camera, "Require the Kaleido write to execute")
    assert "assert_junit_executed.py pytest-browser.xml" in gate
    assert "--require-file tests/render/test_kaleido_capability.py" in gate


def test_browser_job_runs_the_webgl_scale_conformance():
    camera = _job("camera-webgl")
    browser = _step(camera, "Run orthographic, perspective, and reset browser regression")
    # The WebGL viewer is the one backend of the physical-scale suite that
    # only a real browser can measure; the fast and full jobs skip it.
    assert "tests/conformance/test_scale_webgl_browser.py" in browser
    assert 'MATTERVIS_REQUIRE_BROWSER: "1"' in browser


def test_js_contract_list_failure_or_empty_list_fails_the_step():
    step = _step(_job("js-contracts"), "Run JS contract tests")
    # Process substitution drops the generator's exit status.
    assert "< <(" not in step
    assert "set -euo pipefail" in step
    assert "list_node_contract_tests.py > " in step
    assert 'if [ "${#files[@]}" -eq 0 ]' in step
    assert step.index("list_node_contract_tests.py") < step.index("python -m pytest")
    assert step.index('"${#files[@]}" -eq 0') < step.index("python -m pytest")
