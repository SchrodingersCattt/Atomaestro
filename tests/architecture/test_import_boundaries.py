"""Static module graph for workbench ownership, including local and literal lazy imports."""

from __future__ import annotations

import ast
from functools import lru_cache
from importlib.util import resolve_name
from pathlib import Path

import networkx as nx


ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "mat_viewer"


def _imports(name, path, modules, exports=None):
    package = name if path.stem == "__init__" else name.rpartition(".")[0]
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    nodes = list(ast.walk(tree))
    loaders = {"__import__"}
    libraries = set()
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
                if alias.name == "importlib":
                    libraries.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom):
            source = resolve_name("." * node.level + (node.module or ""), package)
            for alias in node.names:
                submodule = f"{source}.{alias.name}"
                if submodule in modules:
                    yield submodule
                else:
                    yield (exports or {}).get((source, alias.name), source)
                if source == "importlib" and alias.name == "import_module":
                    loaders.add(alias.asname or alias.name)
    # For a lookup table of lazy exports, conservatively include each local
    # module literal in the file. Arbitrary runtime-generated names are opaque.
    strings = {n.value for n in nodes if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    for call in (n for n in nodes if isinstance(n, ast.Call) and n.args):
        function = call.func
        direct = isinstance(function, ast.Name) and function.id in loaders
        qualified = (isinstance(function, ast.Attribute) and function.attr == "import_module"
                     and isinstance(function.value, ast.Name) and function.value.id in libraries)
        if not (direct or qualified):
            continue
        value = call.args[0]
        names = {value.value} if isinstance(value, ast.Constant) and isinstance(value.value, str) else strings
        anchor = package
        if len(call.args) > 1 and isinstance(call.args[1], ast.Constant) and isinstance(call.args[1].value, str):
            anchor = call.args[1].value
        for literal in names:
            # Only importable dotted names can express an internal module.
            if not literal.lstrip(".") or not all(s.isidentifier() for s in literal.lstrip(".").split(".")):
                continue
            try:
                yield resolve_name(literal, anchor)
            except ImportError:
                continue


@lru_cache(maxsize=1)
def _graph(package=PACKAGE):
    modules = {".".join(path.relative_to(package.parent).with_suffix("").parts).removesuffix(".__init__"): path
               for path in package.rglob("*.py")}
    # Resolve named exports on a package to the module providing the symbol.
    # A version import, for instance, does not call every lazy facade in __init__.
    exports = {}
    for name, path in modules.items():
        if path.stem != "__init__":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        statements = list(tree.body)
        for node in tree.body:
            if isinstance(node, ast.Try):
                statements.extend(node.body)
        for node in statements:
            if isinstance(node, ast.ImportFrom) and node.module:
                source = resolve_name("." * node.level + node.module, name)
                for alias in node.names:
                    exports[name, alias.asname or alias.name] = source
    graph = nx.DiGraph()
    graph.add_nodes_from(modules)
    graph.add_edges_from((name, target) for name, path in modules.items()
                         for target in _imports(name, path, modules, exports) if target in modules and target != name)
    return graph


def _in(module, prefix):
    return module == prefix or module.startswith(prefix + ".")


def test_scientific_layers_keep_transitive_import_boundaries():
    graph = _graph()
    rules = {
        "structure": ("app", "workbench"),
        "loader": ("workbench",),
        # Native loaders use scientific codecs. Rendering must not reach an
        # effect session, mutating operations, or application callbacks.
        "render": ("app", "effects.session", "effects.operations"),
        "workbench": ("app", "api"),
    }
    violations = []
    for package, forbidden in rules.items():
        for source in (m for m in graph if _in(m, "mat_viewer." + package)):
            reachable = nx.single_source_shortest_path(graph, source)
            for target in forbidden:
                paths = [path for m, path in reachable.items() if _in(m, "mat_viewer." + target)]
                if paths:
                    violations.append(" -> ".join(min(paths, key=len)))
    for left, right in graph.edges:
        if _in(left, "mat_viewer.render") and _in(right, "mat_viewer.effects"):
            violations.append(f"{left} -> {right}")
    assert not violations, "\n" + "\n".join(violations)


def test_workbench_and_native_codec_have_no_module_cycles():
    graph = _graph()
    scientific = ("mat_viewer.workbench", "mat_viewer.effects.native_io", "mat_viewer.effects.crystal_codec")
    for component in nx.strongly_connected_components(graph):
        if len(component) > 1 and any(_in(m, prefix) for m in component for prefix in scientific):
            cycle = nx.find_cycle(graph.subgraph(component))
            raise AssertionError("Import cycle: " + " -> ".join([left for left, _ in cycle] + [cycle[0][0]]))


def test_science_construction_does_not_reach_projection():
    graph = _graph()
    for module in ("forward_crystals", "periodic_bundles"):
        reachable = nx.descendants(graph, f"mat_viewer.workbench.{module}")
        assert not any(_in(m, "mat_viewer.render") or m.endswith(("_preview", ".artifact_projection"))
                       for m in reachable), sorted(reachable)


def test_import_graph_resolves_relative_reexports_and_lazy_imports(tmp_path):
    package = tmp_path / "sample"
    package.mkdir()
    (package / "__init__.py").write_text("from . import a\n")
    (package / "a.py").write_text("from importlib import import_module as load\nload('.b', __package__)\n")
    (package / "b.py").write_text("import importlib as lib\nlib.import_module('sample.c')\n")
    (package / "c.py").write_text("__import__('sample.a')\n")
    graph = _graph(package)
    assert graph.has_edge("sample", "sample.a")
    assert {"sample.a", "sample.b", "sample.c"} in nx.strongly_connected_components(graph)


def test_projection_and_benchmark_do_not_import_the_dash_view_module():
    benchmark = ROOT / "scripts" / "benchmark_scientific_workbench.py"
    projection = PACKAGE / "workbench" / "artifact_projection.py"
    for name, source in (("benchmark", benchmark), ("mat_viewer.workbench.artifact_projection", projection)):
        assert not any(_in(dependency, "mat_viewer.app") or _in(dependency, "dash")
                       for dependency in _imports(name, source, _graph()))
