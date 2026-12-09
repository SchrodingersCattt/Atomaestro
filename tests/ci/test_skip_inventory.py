"""The skip inventory matches the tree, and private CIFs are not skip gates."""

from __future__ import annotations

import ast
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
INVENTORY = Path(__file__).with_name("skip_inventory.json")
def _private_cif_names() -> tuple[str, ...]:
    return tuple(stem + ".cif" for stem in ("HPEP", "MPEP", "PEP", "SY"))


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _reason(node: ast.Call) -> str:
    parts: list[str] = []
    for arg in node.args:
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            parts.append(arg.value)
    for keyword in node.keywords:
        if isinstance(keyword.value, ast.Constant) and isinstance(keyword.value.value, str):
            parts.append(keyword.value.value)
    return " ".join(parts)


def live_inventory() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for path in sorted((ROOT / "tests").rglob("*.py")):
        if path.name == "test_skip_inventory.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        relative = path.relative_to(ROOT).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = _call_name(node.func)
            if name not in {"skip", "skipif", "importorskip"}:
                continue
            rows.append({
                "file": relative,
                "line": node.lineno,
                "kind": name,
                "reason": _reason(node),
            })
    return rows


def test_private_cifs_are_not_skip_gates():
    for path in (ROOT / "tests").rglob("*.py"):
        text = path.read_text(encoding="utf-8", errors="replace")
        for name in _private_cif_names():
            assert name not in text, f"{path.relative_to(ROOT)} still mentions {name}"


def test_skip_inventory_matches_the_tree():
    expected = json.loads(INVENTORY.read_text(encoding="utf-8"))
    actual = live_inventory()
    assert actual == expected
