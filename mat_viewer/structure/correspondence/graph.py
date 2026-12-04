"""Unique element-labelled map after MolCrysKit molecule matching."""

from __future__ import annotations

from collections import Counter

from ...mck_compat import assert_unique_symbol_isomorphism


MAX_GRAPH_MATCH_SITES = 128


def unique_graph_mapping(inputs, same_cell: bool) -> dict:
    """Map source site IDs to target site IDs when the graph match is unique."""

    from molcrys_kit.operations.interpolation import match_molecules, match_molecules_vc

    source, target = inputs.crystal, inputs.target
    if (
        inputs.snapshot.n_sites > MAX_GRAPH_MATCH_SITES
        or inputs.target_snapshot.n_sites > MAX_GRAPH_MATCH_SITES
    ):
        raise ValueError("automatic matching exceeds the 128-site limit; supply site_map")
    for crystal in (source, target):
        counts = Counter(molecule.get_chemical_formula() for molecule in crystal.molecules)
        if any(count > 1 for count in counts.values()):
            raise ValueError(
                "multiple molecules have the same formula; declare their correspondence in site_map"
            )
    if any(
        site.occupancy < 1.0 or site.disorder_group
        for snap in (inputs.snapshot, inputs.target_snapshot)
        for site in snap.sites
    ):
        raise ValueError("unresolved disorder needs an explicit site_map")
    matches = (match_molecules if same_cell else match_molecules_vc)(source, target, max_isomorphisms=2)
    source_ids = {
        (site.molecule_index, site.local_index): site.site_id for site in inputs.snapshot.sites
    }
    target_ids = {
        (site.molecule_index, site.local_index): site.site_id for site in inputs.target_snapshot.sites
    }
    result = {}
    for match in matches:
        left, right = source.molecules[match.idx_a], target.molecules[match.idx_b]
        chosen = dict(enumerate(map(int, match.atom_mapping)))
        assert_unique_symbol_isomorphism(left.get_graph(), right.get_graph(), chosen)
        for left_index, right_index in chosen.items():
            result[source_ids[match.idx_a, left_index]] = target_ids[match.idx_b, right_index]
    return result
