"""pyproject pins match the tested combination and name what is unsupported."""

from __future__ import annotations

from pathlib import Path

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
    for name in ("numpy", "ase", "networkx", "pymatgen"):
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
