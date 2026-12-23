"""Only the disorder module and the file adapters read raw disorder fields."""

from __future__ import annotations

import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "mat_viewer"
# ``occ`` is also reported as data (tables, hover text); those readers may use
# it, but no other module may look at PART tags or loader disorder flags.
RAW = {"dg", "da", "_is_minor", "_mv_auto_disorder_group", "_mv_auto_disorder_assembly"}
# The perf oracle records source fields verbatim to compare two loads.
OWNERS = ("disorder/", "loader/", "structure/cif_parse.py", "perf/oracle.py")


def _reads(tree: ast.AST):
    for node in ast.walk(tree):
        key = None
        if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
            key = node.slice
        elif isinstance(node, ast.Call) and node.args:
            function = node.func
            if isinstance(function, ast.Attribute) and function.attr == "get":
                key = node.args[0]
            elif isinstance(function, ast.Name) and function.id in ("_field", "getattr"):
                key = node.args[1] if len(node.args) > 1 else None
        elif isinstance(node, ast.Compare) and isinstance(node.ops[0], ast.In):
            key = node.left
        if isinstance(key, ast.Constant) and key.value in RAW:
            yield node.lineno, key.value


def test_raw_disorder_fields_have_one_reader():
    found = [
        f"{relative}:{line} reads {name!r}"
        for source in sorted(PACKAGE.rglob("*.py"))
        for relative in [source.relative_to(PACKAGE).as_posix()]
        if not relative.startswith(OWNERS)
        for line, name in _reads(ast.parse(source.read_text(encoding="utf-8")))
    ]
    assert not found, "\n".join(found)
