"""The skip inventory matches the tree, and private CIFs are not skip gates.

The inventory is compared as a multiset of ``(file, kind, reason)``.
Line numbers are not part of it, so code that moves inside a file with
skips does not fail this test. Adding, removing, or rewording a
``skip``, ``skipif``, or ``importorskip`` call does.

After an intended change, regenerate ``skip_inventory.json`` with::

    python tests/ci/test_skip_inventory.py --update

``python tests/ci/test_skip_inventory.py`` without ``--update`` prints
the difference and exits non-zero when the file is out of date.
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
INVENTORY = Path(__file__).with_name("skip_inventory.json")
UPDATE_COMMAND = "python tests/ci/test_skip_inventory.py --update"
FIELDS = ("file", "kind", "reason")
SKIP_CALLS = frozenset({"skip", "skipif", "importorskip"})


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


def _key(row: dict[str, object]) -> tuple[str, str, str]:
    return tuple(str(row[field]) for field in FIELDS)  # type: ignore[return-value]


def rows_for_source(source: str, relative: str) -> list[dict[str, str]]:
    """Skip calls in one file, without line numbers."""

    rows: list[dict[str, str]] = []
    for node in ast.walk(ast.parse(source, filename=relative)):
        if not isinstance(node, ast.Call):
            continue
        name = _call_name(node.func)
        if name not in SKIP_CALLS:
            continue
        rows.append({"file": relative, "kind": name, "reason": _reason(node)})
    return rows


def live_inventory() -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for path in sorted((ROOT / "tests").rglob("*.py")):
        if path.name == "test_skip_inventory.py":
            continue
        relative = path.relative_to(ROOT).as_posix()
        rows.extend(rows_for_source(path.read_text(encoding="utf-8"), relative))
    return sorted(rows, key=_key)


def inventory_difference(
    expected: list[dict[str, object]],
    actual: list[dict[str, object]],
) -> tuple[list[tuple[str, str, str]], list[tuple[str, str, str]]]:
    """Return ``(new, removed)`` rows. Any ``line`` field is ignored."""

    wanted = Counter(_key(row) for row in expected)
    found = Counter(_key(row) for row in actual)
    return sorted((found - wanted).elements()), sorted((wanted - found).elements())


def write_inventory(path: Path = INVENTORY) -> list[dict[str, str]]:
    rows = live_inventory()
    path.write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return rows


def test_private_cifs_are_not_skip_gates():
    for path in (ROOT / "tests").rglob("*.py"):
        text = path.read_text(encoding="utf-8", errors="replace")
        for name in _private_cif_names():
            assert name not in text, f"{path.relative_to(ROOT)} still mentions {name}"


def test_skip_inventory_matches_the_tree():
    expected = json.loads(INVENTORY.read_text(encoding="utf-8"))
    new, removed = inventory_difference(expected, live_inventory())
    assert not new and not removed, (
        f"tests/ci/skip_inventory.json is out of date. After an intended change run\n"
        f"    {UPDATE_COMMAND}\n"
        f"new skips: {new}\nremoved skips: {removed}"
    )


def test_inventory_file_is_the_generated_form():
    rows = json.loads(INVENTORY.read_text(encoding="utf-8"))
    assert all(set(row) == set(FIELDS) for row in rows), "rows carry only file, kind, reason"
    assert rows == sorted(rows, key=_key), f"rows are not sorted; run {UPDATE_COMMAND}"


def test_moving_a_skip_inside_its_file_changes_nothing():
    source = 'import pytest\n\n\ndef test_a():\n    pytest.skip("needs x")\n'
    shifted = "# a new header line\n\n" + source.replace("def test_a", "X = 1\n\n\ndef test_a")
    relative = "tests/sample_skip.py"
    assert rows_for_source(source, relative) == rows_for_source(shifted, relative)
    assert inventory_difference(
        rows_for_source(source, relative), rows_for_source(shifted, relative)
    ) == ([], [])


def test_added_removed_and_reworded_skips_are_reported():
    row = {"file": "tests/sample_skip.py", "kind": "skip", "reason": "needs x"}
    legacy = dict(row, line=12)
    assert inventory_difference([legacy], [row]) == ([], [])
    assert inventory_difference([row], [row, row]) == ([_key(row)], [])
    assert inventory_difference([row, row], [row]) == ([], [_key(row)])
    reworded = dict(row, reason="needs y")
    assert inventory_difference([row], [reworded]) == ([_key(reworded)], [_key(row)])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check or regenerate tests/ci/skip_inventory.json.")
    parser.add_argument("--update", action="store_true", help="rewrite the inventory from the tree")
    args = parser.parse_args(argv)
    if args.update:
        rows = write_inventory()
        print(f"wrote {len(rows)} skip rows to {INVENTORY.relative_to(ROOT).as_posix()}")
        return 0
    expected = json.loads(INVENTORY.read_text(encoding="utf-8"))
    new, removed = inventory_difference(expected, live_inventory())
    for row in new:
        print("new skip:", row)
    for row in removed:
        print("removed skip:", row)
    if new or removed:
        print(f"run {UPDATE_COMMAND} after an intended change")
        return 1
    print("skip inventory matches the tree")
    return 0


if __name__ == "__main__":
    sys.exit(main())
