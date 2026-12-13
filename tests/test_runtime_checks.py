"""Production checks stay active under ``python -O``: no runtime ``assert``."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[1] / "mat_viewer"
CHECKED_MODULES = (
    "app/normalizers.py",
    "render/property_planning.py",
    "render/fast_animation.py",
    "tui/app.py",
    "properties/__init__.py",
    "loader/property_sidecar.py",
)


@pytest.mark.parametrize("relative", CHECKED_MODULES)
def test_module_uses_no_assert_for_runtime_checks(relative):
    tree = ast.parse((PACKAGE / relative).read_text(encoding="utf-8"))
    lines = [node.lineno for node in ast.walk(tree) if isinstance(node, ast.Assert)]
    assert lines == [], f"{relative} uses assert at line(s) {lines}"


def test_render_property_context_rejects_a_missing_spec(monkeypatch):
    from mat_viewer.render import property_planning

    monkeypatch.setattr(
        property_planning, "coerce_atom_property_color_spec", lambda _value: None
    )
    with pytest.raises(ValueError, match="color spec is required"):
        property_planning.resolve_render_property_context(object(), {"fields": ["x"]})


def test_state_normalizer_rejects_a_missing_spec(monkeypatch):
    import mat_viewer.properties as properties
    from mat_viewer.app.normalizers import _normalize_atom_property_color

    monkeypatch.setattr(properties, "coerce_atom_property_color_spec", lambda _value: None)
    with pytest.raises(ValueError, match="color spec is required"):
        _normalize_atom_property_color({"fields": ["x"]})
