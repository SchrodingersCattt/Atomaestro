"""pyproject pins match the tested combination and name what is unsupported."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from packaging.requirements import Requirement

from mat_viewer.distribution.dependencies import (
    PLATFORMDIRS_SPEC,
    PLOTLY_JS_PRIVATE_FIELDS,
    TESTED_PINS,
    UNSUPPORTED_COMBINATIONS,
    requirement,
)
from mat_viewer.mck_compat.registry import PIN


REPO = Path(__file__).resolve().parents[2]


def _pyproject():
    try:
        import tomllib
    except ModuleNotFoundError:  # pragma: no cover - Python 3.10
        import tomli as tomllib

    return tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))


def test_runtime_pins_match_the_merge_gate_lock() -> None:
    project = _pyproject()["project"]
    dependencies = project["dependencies"]
    for name in ("numpy", "ase", "networkx", "pymatgen", "plotly"):
        assert requirement(name) in dependencies
    assert requirement("molcrys-kit") in dependencies
    assert PLATFORMDIRS_SPEC in dependencies
    extras = project["optional-dependencies"]
    for extra in ("plotly", "plotly-export", "web", "all"):
        assert requirement("plotly") in extras[extra]
    for extra in ("web", "all"):
        assert requirement("dash") in extras[extra]
        assert not any(item.startswith("dash>=") for item in extras[extra])
    assert PIN == TESTED_PINS["molcrys-kit"]
    lock = (REPO / "requirements" / "ci-constraints.txt").read_text(encoding="utf-8")
    for name, version in TESTED_PINS.items():
        assert f"{name}=={version}" in lock
    assert "platformdirs==4.12.4" in lock
    platformdirs = Requirement(PLATFORMDIRS_SPEC)
    assert platformdirs.name == "platformdirs"
    assert platformdirs.specifier.contains("4.12.4")


def _resolved_versions(target: str, report_path: Path) -> dict[str, str]:
    env = os.environ.copy()
    env.pop("PIP_CONSTRAINT", None)
    env.pop("PIP_REQUIREMENTS", None)
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--dry-run",
            "--ignore-installed",
            "--no-input",
            "--report",
            str(report_path),
            target,
        ],
        cwd=REPO,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    report = json.loads(report_path.read_text(encoding="utf-8"))
    versions: dict[str, str] = {}
    for item in report["install"]:
        metadata = item["metadata"]
        versions[str(metadata["name"]).lower()] = str(metadata["version"])
    return versions


@pytest.mark.timeout(120)
@pytest.mark.parametrize("target", [".", ".[web]"])
def test_clean_install_resolves_tested_plotly(target: str, tmp_path: Path) -> None:
    versions = _resolved_versions(target, tmp_path / "report.json")
    assert versions["plotly"] == TESTED_PINS["plotly"]
    if target == ".[web]":
        assert versions["dash"] == TESTED_PINS["dash"]
    else:
        assert "dash" not in versions


def test_unsupported_combinations_are_explicit() -> None:
    text = "\n".join(UNSUPPORTED_COMBINATIONS)
    for phrase in (
        "2.2.6",
        "2.5",
        "3.29.0",
        "0.9.0",
        "2.18.2",
        "4.5.0",
        "7.1.0",
        PLOTLY_JS_PRIVATE_FIELDS,
        "networkx",
        "pymatgen",
    ):
        assert phrase in text
    assert "dash 4.5.0 combined with any plotly other than 7.1.0" in text
