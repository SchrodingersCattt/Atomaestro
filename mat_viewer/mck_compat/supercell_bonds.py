"""Lift source BondRecords through the MCK 0.9.x supercell operation.

MCK copies the sites and their arrays, but drops the per-molecule bond
records. Its fallback graph can then lose periodic cycles and replace
short coordination vectors by distances across an unwrapped input molecule.
"""

from __future__ import annotations

import copy
from collections import defaultdict

import numpy as np
from molcrys_kit.periodic import adapt_caller_graph, equivalent_supercell, quotient_components
from molcrys_kit.structures.molecule import CrystalMolecule

from ..structure.connectivity import integer_image
from .registry import require_supported_molcryskit


def _component_atoms(result, generated, indices):
    """Gather atom arrays and ASE constraints from the contributing tile copies."""
    from ase import Atoms

    by_molecule = defaultdict(list)
    for destination, index in enumerate(indices):
        site = generated[index]
        by_molecule[site.molecule_index].append((destination, site.local_index))
    parts = []
    destinations = []
    for molecule_index, rows in by_molecule.items():
        positions, local_indices = zip(*rows)
        parts.append(result.molecules[molecule_index][list(local_indices)])
        destinations.append(list(positions))

    # Each connected component comes from copies of the same source molecule.
    # Concatenating per field retains user arrays and widens string dtypes for
    # replicated site IDs. Unrelated guest molecules can have a different schema.
    order = np.argsort(np.concatenate(destinations))
    arrays = {
        key: np.concatenate([part.arrays[key] for part in parts])[order]
        for key in parts[0].arrays
        if key != "molecule_index"
    }
    atoms = Atoms(numbers=arrays.pop("numbers"), positions=arrays.pop("positions"),
                  cell=result.lattice, pbc=result.pbc)
    for key, values in arrays.items():
        atoms.set_array(key, values)

    constraints = []
    for part, positions in zip(parts, destinations):
        if not part.constraints:
            continue
        # ASE owns index remapping (including multi-site constraints). Put
        # this part first, then permute the constrained atoms to output order.
        positions_set = set(positions)
        perm = positions + [i for i in range(len(atoms)) if i not in positions_set]
        reordered = atoms[perm]
        reordered.set_constraint(copy.deepcopy(part.constraints))
        restored = reordered[np.argsort(perm)].constraints
        if len(restored) != len(part.constraints):
            raise ValueError("cannot remap a source constraint into the supercell component")
        constraints.extend(restored)
    atoms.set_constraint(constraints)
    return atoms


def preserve_supercell_bonds(source, result, scaling, mappings):
    """Reattach exactly the replicated source edges to the MCK-created sites."""
    require_supported_molcryskit()
    sites = source.get_site_records()
    if not sites:
        return
    bonds = source.get_bond_records()
    original_positions = np.asarray([site.cartesian_position_A for site in sites])
    inverse = np.linalg.inv(source.lattice)
    edges = []
    for index, bond in enumerate(bonds):
        left, right = bond.left_global_index, bond.right_global_index
        # create_supercell translates the stored Cartesian sites. Use that
        # gauge when choosing which replica contains the other endpoint.
        offset = np.asarray(bond.vector_A) - (original_positions[right] - original_positions[left])
        shift = integer_image(offset @ inverse, what="source supercell bond image")
        edges.append((str(index), str(left), str(right), tuple(shift)))
    parent = adapt_caller_graph([str(s.global_index) for s in sites], edges, pbc=source.pbc)
    lifted = equivalent_supercell(parent.graph, np.diag(scaling))
    by_image = {
        (row["source_global_index"], tuple(row["image"])): row["output_global_index"]
        for row in mappings
    }
    index_by_node = {
        node: by_image[int(parent_node), image]
        for node, parent_node, image in lifted.replication.node_images
    }
    by_edge = {edge: bonds[int(parent_edge)] for edge, parent_edge, _ in lifted.replication.edge_sources}
    generated = result.get_site_records()
    positions = np.asarray([site.cartesian_position_A for site in generated])
    folds = np.asarray([site.image_shift for site in generated])
    records = []
    changed_partitions = set()
    for edge in lifted.graph.edges:
        left, right = index_by_node[edge.source], index_by_node[edge.target]
        a, b = generated[left].molecule_index, generated[right].molecule_index
        if a != b:
            changed_partitions.update((a, b))
        shift = np.asarray(edge.image_shift)
        vector = positions[right] - positions[left] + shift @ result.lattice
        source_bond = by_edge[edge.edge_id]
        # Edge normalization may reverse either orientation. A translated
        # source vector must survive one of them, including in an oblique cell.
        reference = np.asarray(source_bond.vector_A)
        if not (np.allclose(vector, reference, atol=1e-7, rtol=0)
                or np.allclose(vector, -reference, atol=1e-7, rtol=0)):
            raise ValueError("replicated bond does not preserve its source vector")
        records.append({
            "left": left, "right": right, "role": source_bond.role, "vector": vector.tolist(),
            "right_image_shift": (shift + folds[right] - folds[left]).tolist(),
        })

    # Keep intact molecule copies, including deliberately disconnected
    # selections. Where an edge crosses tile ownership, its actual connected
    # component is the new molecule. Global site IDs and array order stay put.
    components = {}
    if changed_partitions:
        components = {
            index_by_node[node]: i
            for i, component in enumerate(quotient_components(lifted.graph))
            for node in component.node_ids
        }
    groups = defaultdict(list)
    for site in generated:
        idx, mol = site.global_index, site.molecule_index
        key = ("component", components[idx]) if mol in changed_partitions else ("copy", mol)
        groups[key].append(idx)
    by_left = defaultdict(list)
    for record in records:
        by_left[record["left"]].append(record)

    molecules = []
    for (kind, old_index), indices in groups.items():
        if kind == "copy":
            molecule = result.molecules[old_index]
            # Input global indices can be interleaved across molecules.
            indices = sorted(indices, key=lambda i: generated[i].local_index)
        else:
            atoms = _component_atoms(result, generated, indices)
            molecule = CrystalMolecule(atoms, crystal=result, check_pbc=False)
            molecule.info = copy.deepcopy(result.molecules[generated[indices[0]].molecule_index].info)
        local = {idx: i for i, idx in enumerate(indices)}
        group_records = [r for idx in indices for r in by_left[idx]]
        molecule.info["atom_indices"] = indices
        molecule.info["bond_records"] = group_records
        molecule.info.pop("bond_pairs", None)
        # MCK projects explicit multiedges plus any other pair in this simple
        # molecule graph. Only the source-owned pairs may survive that union.
        graph = molecule.get_graph()
        graph.remove_edges_from(list(graph.edges))
        for record in group_records:
            a, b = local[record["left"]], local[record["right"]]
            graph.add_edge(
                a, b, vector=np.asarray(record["vector"]), image_shift=record["right_image_shift"],
                distance=float(np.linalg.norm(record["vector"])), role=record["role"],
            )
        molecules.append(molecule)
    result.molecules = molecules
