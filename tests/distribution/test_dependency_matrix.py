"""pyproject ranges stay installable and the CI lock stays exact."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet

from mat_viewer.distribution.dependencies import (
    PLATFORMDIRS_SPEC,
    PLOTLY_JS_PRIVATE_FIELDS,
    TESTED_PINS,
    UNSUPPORTED_COMBINATIONS,
    requirement,
)
from mat_viewer.mck_compat.registry import PIN


REPO = Path(__file__).resolve().parents[2]
CONSTRAINTS = REPO / "requirements" / "ci-constraints.txt"

BASE_DEPENDENCIES = (
    "numpy>=2.2,<2.5",
    "matplotlib",
    "pillow",
    "ase>=3.29,<3.30",
    "pydantic>=2,<3",
    "platformdirs>=4.2,<5",
    "molcrys-kit[desktop]>=0.9.0,<0.10.0",
)
PLOTLY_SPEC = "plotly>=5,<8"
DASH_SPEC = "dash>=2.18.2,<4.6"
_EXCLUDED_BASE_PREFIXES = ("networkx", "pymatgen", "plotly", "dash")


def _pyproject():
    try:
        import tomllib
    except ModuleNotFoundError:  # pragma: no cover - Python 3.10
        import tomli as tomllib

    return tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))


def test_pyproject_ranges_and_ci_lock_pins() -> None:
    project = _pyproject()["project"]
    dependencies = project["dependencies"]
    assert tuple(dependencies) == BASE_DEPENDENCIES
    for name in ("numpy", "ase", "molcrys-kit", "platformdirs"):
        assert requirement(name) in dependencies
    assert requirement("numpy") == "numpy>=2.2,<2.5"
    assert requirement("ase") == "ase>=3.29,<3.30"
    assert requirement("molcrys-kit") == "molcrys-kit[desktop]>=0.9.0,<0.10.0"
    assert requirement("platformdirs") == PLATFORMDIRS_SPEC
    assert requirement("plotly") == PLOTLY_SPEC
    assert requirement("dash") == DASH_SPEC
    for item in dependencies:
        assert "==" not in item
        lowered = item.lower()
        for prefix in _EXCLUDED_BASE_PREFIXES:
            assert not lowered.startswith(prefix), item

    extras = project["optional-dependencies"]
    assert extras["plotly"] == [PLOTLY_SPEC]
    assert extras["plotly-export"] == [PLOTLY_SPEC, "kaleido"]
    assert extras["web"] == [
        PLOTLY_SPEC,
        DASH_SPEC,
        "flask-sock",
        "flask-compress",
    ]
    assert PLOTLY_SPEC in extras["all"]
    assert DASH_SPEC in extras["all"]
    for extra_name, items in extras.items():
        for item in items:
            assert "==" not in item, (extra_name, item)
    for extra in ("plotly", "plotly-export", "web", "all"):
        assert requirement("plotly") in extras[extra]
    for extra in ("web", "all"):
        assert requirement("dash") in extras[extra]

    assert PIN == TESTED_PINS["molcrys-kit"] == "0.9.0"
    lock = CONSTRAINTS.read_text(encoding="utf-8")
    for name, version in TESTED_PINS.items():
        assert f"{name}=={version}" in lock
    assert "platformdirs==4.12.4" in lock
    platformdirs = Requirement(PLATFORMDIRS_SPEC)
    assert platformdirs.name == "platformdirs"
    assert platformdirs.specifier.contains("4.12.4")


def _resolved_versions(
    target: str,
    report_path: Path,
    *,
    constraints: Path | None = None,
) -> dict[str, str]:
    env = os.environ.copy()
    env.pop("PIP_CONSTRAINT", None)
    env.pop("PIP_REQUIREMENTS", None)
    command = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--dry-run",
        "--ignore-installed",
        "--no-input",
        "--report",
        str(report_path),
    ]
    if constraints is not None:
        command.extend(["-c", str(constraints)])
    command.append(target)
    completed = subprocess.run(
        command,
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


@pytest.mark.timeout(180)
def test_unconstrained_base_install_keeps_numpy_in_range(tmp_path: Path) -> None:
    versions = _resolved_versions(".", tmp_path / "report.json")
    assert SpecifierSet(">=2.2,<2.5").contains(versions["numpy"])
    assert "dash" not in versions


@pytest.mark.timeout(180)
@pytest.mark.parametrize("target", [".", ".[web]"])
def test_constraint_file_resolves_the_tested_pins(
    target: str, tmp_path: Path
) -> None:
    versions = _resolved_versions(
        target,
        tmp_path / "report.json",
        constraints=CONSTRAINTS,
    )
    assert versions["numpy"] == TESTED_PINS["numpy"]
    assert versions["ase"] == TESTED_PINS["ase"]
    assert versions["molcrys-kit"] == TESTED_PINS["molcrys-kit"]
    if target == ".[web]":
        assert versions["dash"] == TESTED_PINS["dash"]
        assert versions["plotly"] == TESTED_PINS["plotly"]
    else:
        assert "dash" not in versions


def test_unsupported_combinations_name_the_declared_bounds() -> None:
    text = "\n".join(UNSUPPORTED_COMBINATIONS)
    for phrase in (
        "numpy>=2.5",
        ">=3.29,<3.30",
        ">=0.9.0,<0.10.0",
        "0.9.0 and 0.9.1 are verified",
        ">=2.18.2,<4.6",
        ">=5,<8",
        PLOTLY_JS_PRIVATE_FIELDS,
        "2.2.6",
        "3.29.0",
        "4.5.0",
        "7.1.0",
    ):
        assert phrase in text
    lowered = text.lower()
    assert "has not landed" not in lowered
    assert "runtime gate is missing" not in lowered
    assert "no wider" not in lowered
