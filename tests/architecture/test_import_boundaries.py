"""Layer import boundaries for the scientific workbench.

``structure`` does not import ``app`` or ``workbench``. ``loader`` does not
import ``workbench``. ``render`` does not import ``effects`` or ``app``.
``workbench`` does not import ``app`` or ``api``.
"""

from __future__ import annotations

import ast
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "mat_viewer"

RULES = {
    "structure": frozenset({"app", "workbench"}),
    "loader": frozenset({"workbench"}),
    "render": frozenset({"effects", "app"}),
    "workbench": frozenset({"app", "api"}),
}


def _imported_packages(path: Path) -> set[str]:
    chain = list(path.relative_to(PACKAGE).parts[:-1])
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = []
            if node.level == 0 and node.module:
                names.append(node.module)
            elif node.level:
                up = node.level - 1
                if up > len(chain):
                    continue
                base = chain[: len(chain) - up]
                extra = node.module.split(".") if node.module else []
                if base:
                    found.add(base[0])
                elif extra:
                    found.add(extra[0])
                continue
        else:
            continue
        for name in names:
            if name == "mat_viewer" or name.startswith("mat_viewer."):
                bits = name.split(".")
                if len(bits) > 1:
                    found.add(bits[1])
    return found


def test_layer_imports_stay_inside_their_contracts():
    violations = []
    for package, forbidden in RULES.items():
        for path in sorted((PACKAGE / package).rglob("*.py")):
            hit = _imported_packages(path) & forbidden
            for name in sorted(hit):
                violations.append(f"{path.relative_to(PACKAGE)} imports {name}")
    assert not violations, "architecture import boundaries:\n" + "\n".join(violations)


def test_projection_and_benchmark_do_not_import_the_dash_view_module():
    benchmark = (ROOT / "scripts" / "benchmark_scientific_workbench.py").read_text(encoding="utf-8")
    projection = (PACKAGE / "workbench" / "artifact_projection.py").read_text(encoding="utf-8")
    tree = ast.parse(benchmark)
    imported = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
        elif isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
    assert "mat_viewer.app.science_views" not in imported
    assert "mat_viewer.app" not in projection
    assert "dash" not in projection
