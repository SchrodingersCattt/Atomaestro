"""A missing optional extra skips the module off CI and fails it on CI.

``require_capability`` is called at module level before the imports that
need the extra (``tests/render/test_mask_clip_frame.py``). A plain
``pytest.skip`` there is a collection error, not a skip.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

import pytest

import _optional_capability

ROOT = Path(__file__).resolve().parents[2]
TESTS = ROOT / "tests"

_MISSING_MODULE = """
import _optional_capability


class _Missing:
    def available(self):
        return False

    def to_dict(self):
        return {"install": "pip install example-extra"}


_optional_capability.CAPABILITY_REGISTRY = {"example": _Missing()}
_optional_capability.require_capability("example")


def test_not_collected_when_the_extra_is_missing():
    raise AssertionError("the module-level skip did not stop collection")
"""

_PRESENT_MODULE = """
def test_present():
    assert True
"""


class _Missing:
    def available(self) -> bool:
        return False

    def to_dict(self) -> dict[str, str]:
        return {"install": "pip install example-extra"}


def _run(tmp_path: Path, *, required: bool) -> tuple[int, str]:
    suite = tmp_path / "suite"
    suite.mkdir()
    (suite / "test_missing_extra_module.py").write_text(_MISSING_MODULE, encoding="utf-8")
    (suite / "test_present_module.py").write_text(_PRESENT_MODULE, encoding="utf-8")
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(TESTS), str(ROOT), env.get("PYTHONPATH", "")])
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    env.pop("PYTEST_ADDOPTS", None)
    env.pop("PYTEST_PLUGINS", None)
    if required:
        env["MATTERVIS_REQUIRE_CAPABILITY"] = "1"
    else:
        env.pop("MATTERVIS_REQUIRE_CAPABILITY", None)
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider", str(suite)],
        cwd=suite,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    return completed.returncode, completed.stdout + completed.stderr


def test_skip_is_allowed_at_module_level(monkeypatch):
    monkeypatch.delenv("MATTERVIS_REQUIRE_CAPABILITY", raising=False)
    monkeypatch.setattr(_optional_capability, "CAPABILITY_REGISTRY", {"example": _Missing()})
    with pytest.raises(pytest.skip.Exception) as info:
        _optional_capability.require_capability("example")
    assert info.value.allow_module_level is True
    assert "capability example is not installed" in str(info.value)


def test_required_capability_fails_instead_of_skipping(monkeypatch):
    monkeypatch.setenv("MATTERVIS_REQUIRE_CAPABILITY", "1")
    monkeypatch.setattr(_optional_capability, "CAPABILITY_REGISTRY", {"example": _Missing()})
    with pytest.raises(pytest.fail.Exception, match="capability example is not installed"):
        _optional_capability.require_capability("example")


def test_module_level_call_skips_the_file_without_a_collection_error(tmp_path: Path):
    returncode, report = _run(tmp_path, required=False)
    assert returncode == 0, report
    assert "1 passed" in report and "1 skipped" in report, report
    assert "capability example is not installed" in report, report
    assert "ERROR collecting" not in report, report
    assert "Interrupted" not in report, report


def test_module_level_call_fails_collection_when_ci_requires_the_extra(tmp_path: Path):
    returncode, report = _run(tmp_path, required=True)
    assert returncode != 0, report
    assert "ERROR collecting" in report, report
    assert "capability example is not installed" in report, report
    assert "1 skipped" not in report, report
