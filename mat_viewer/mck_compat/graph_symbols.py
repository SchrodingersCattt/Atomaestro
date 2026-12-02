"""Supply the element symbol the 0.9.x stoichiometry matcher reads."""

from __future__ import annotations


def patch_graph_node_symbols(molecule) -> None:
    """Write each atom's symbol onto the existing graph node.

    No edge is added or perceived. The node index is the molecule-local index.
    """

    graph = molecule.get_graph()
    for index, symbol in enumerate(molecule.get_chemical_symbols()):
        graph.nodes[index]["symbol"] = symbol
