"""MolCrysKit compensations stay in one layer, and correspondence has one resolver."""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

import networkx as nx
import pytest

from mat_viewer.mck_compat import PIN, WORKAROUNDS, assert_unique_symbol_isomorphism, patch_graph_node_symbols
from mat_viewer.structure.correspondence import CorrespondenceRequest, resolve_correspondence


def _site(site_id):
    return SimpleNamespace(site_id=site_id, occupancy=1.0, disorder_group=None)


def _snap(fingerprint, sites, provenance=None):
    return SimpleNamespace(fingerprint=fingerprint, sites=list(sites), provenance=dict(provenance or {}))


def _inputs(source, target):
    return SimpleNamespace(snapshot=source, target_snapshot=target, crystal=None, target=None)


def test_workarounds_name_the_pin_the_defect_and_the_removal_condition():
    assert PIN == "0.9.0"
    ids = {item.id for item in WORKAROUNDS}
    assert ids == {
        "supercell-bond-records",
        "cli-periodic-chain-request",
        "reorient-bond-records",
        "graph-node-symbols",
        "unique-symbol-isomorphism",
        "cif-parallel-images",
    }
    for item in WORKAROUNDS:
        assert item.applies_to == "molcrys-kit==0.9.0"
        assert "0.9" in item.upstream
        assert "No numbered upstream issue" in item.upstream
        assert item.removal.lower().startswith("delete when")


def test_symbol_patch_and_unique_isomorphism():
    graph = nx.Graph([(0, 1)])
    molecule = SimpleNamespace(get_graph=lambda: graph, get_chemical_symbols=lambda: ["C", "O"])
    patch_graph_node_symbols(molecule)
    assert graph.nodes[0]["symbol"] == "C"
    assert graph.nodes[1]["symbol"] == "O"
    assert_unique_symbol_isomorphism(graph, graph, {0: 0, 1: 1})

    ambiguous = nx.Graph()
    ambiguous.add_nodes_from([(0, {"symbol": "C"}), (1, {"symbol": "C"})])
    ambiguous.add_edge(0, 1)
    with pytest.raises(ValueError, match="nonunique"):
        assert_unique_symbol_isomorphism(ambiguous, ambiguous, {0: 0, 1: 1})


def test_shared_resolver_keeps_explicit_identity_and_lineage():
    source = _snap("parent", [_site("a"), _site("b")])
    same = _snap("parent", [_site("a"), _site("b")])
    mapping, method = resolve_correspondence(
        _inputs(source, same), CorrespondenceRequest(), same_cell=True
    )
    assert method == "identical_fingerprint"
    assert mapping == {"a": "a", "b": "b"}

    explicit, explicit_method = resolve_correspondence(
        _inputs(source, _snap("other", [_site("x")])),
        CorrespondenceRequest(site_map={"a": "x"}),
        same_cell=True,
    )
    assert explicit_method == "explicit" and explicit == {"a": "x"}

    child = _snap("child", [_site("out")], {"parent_fingerprint": "parent", "source_to_output": {"a": "out"}})
    lineage, lineage_method = resolve_correspondence(
        _inputs(source, child), CorrespondenceRequest(), same_cell=True
    )
    assert lineage_method == "cf0_lineage" and lineage == {"a": "out"}

    inverse, inverse_method = resolve_correspondence(
        _inputs(child, source), CorrespondenceRequest(), same_cell=False
    )
    assert inverse_method == "inverse_cf0_lineage" and inverse == {"out": "a"}

    with pytest.raises(ValueError, match="injective"):
        resolve_correspondence(
            _inputs(source, _snap("other", [_site("x")])),
            CorrespondenceRequest(site_map={"a": "x", "b": "x"}),
            same_cell=True,
        )


def test_path_and_builders_do_not_keep_the_private_workarounds():
    root = Path(__file__).resolve().parents[2] / "mat_viewer" / "workbench"
    text = {
        name: (root / name).read_text(encoding="utf-8")
        for name in ("path_records.py", "comparison.py", "periodic_bundles.py", "forward_crystals.py", "crystal_builders.py")
    }
    path_tree = ast.parse(text["path_records.py"])
    imported = []
    for node in ast.walk(path_tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    assert any(module.endswith("structure.correspondence") for module in imported)
    assert not any(module.endswith("comparison") for module in imported)
    assert "periodic_chain_cmd" not in text["periodic_bundles.py"]
    assert "GraphMatcher" not in text["comparison.py"]
    assert 'nodes[index]["symbol"]' not in text["forward_crystals.py"]
    assert "def _reorient_bond_records" not in text["crystal_builders.py"]
