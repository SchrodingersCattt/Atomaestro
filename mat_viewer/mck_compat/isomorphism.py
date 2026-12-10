"""Unique element-labelled isomorphism after a MolCrysKit molecule match."""

from __future__ import annotations

from itertools import islice


def assert_unique_symbol_isomorphism(left_graph, right_graph, chosen: dict) -> None:
    """Reject a match that is not the single symbol-labelled isomorphism.

    ``chosen`` maps a left node to a right node. MolCrysKit 0.9.0 can return
    an atom map that is one of several symbol-preserving isomorphisms.
    """

    from .registry import require_supported_molcryskit

    require_supported_molcryskit()
    from networkx.algorithms.isomorphism import GraphMatcher, categorical_node_match

    matcher = GraphMatcher(
        left_graph,
        right_graph,
        node_match=categorical_node_match("symbol", None),
    )
    alternatives = list(islice(matcher.isomorphisms_iter(), 2))
    if len(alternatives) != 1 or alternatives[0] != chosen:
        raise ValueError(
            "MolCrysKit correspondence is nonunique or not graph-isomorphic; supply site_map"
        )
