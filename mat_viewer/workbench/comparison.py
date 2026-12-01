"""Compare two explicit structure inputs in a declared site and lattice basis."""

from __future__ import annotations

from collections import Counter, defaultdict
from itertools import islice
from typing import Any, Literal

import numpy as np
from pydantic import Field

from .contracts import Capability, Inputs, Parameters, Product
from .scientific_contacts import InteractionOptions, Segment, interactions


CELL_MATCH_ATOL_A = 1e-7
MAX_GRAPH_MATCH_SITES = 128


class CompareOptions(Parameters):
    site_map: dict[str, str] | None = Field(
        default=None, description="Explicit source-to-target stable site IDs."
    )
    match: Literal["lineage", "unique_graph"] = "lineage"
    cell_policy: Literal["same_basis", "fractional_source_basis"] = "same_basis"
    include_interactions: bool = True


class ComparisonReport(Parameters):
    mapping_method: str
    site_map: dict[str, str]
    unmatched_source: list[str]
    unmatched_target: list[str]
    cell: dict[str, Any]
    composition_delta: dict[str, int]
    changes_of_species: list[dict]
    displacements: list[dict]
    segments: list[Segment]
    bonds: dict[str, Any]
    contacts: dict[str, Any]


def _graph_map(inputs, same_cell):
    """Require a unique element-labelled molecular graph isomorphism for each MCK match."""
    from networkx.algorithms.isomorphism import GraphMatcher, categorical_node_match
    from molcrys_kit.operations.interpolation import match_molecules, match_molecules_vc

    a, b = inputs.crystal, inputs.target
    if (
        inputs.snapshot.n_sites > MAX_GRAPH_MATCH_SITES
        or inputs.target_snapshot.n_sites > MAX_GRAPH_MATCH_SITES
    ):
        raise ValueError(
            "automatic matching exceeds the 128-site limit; supply site_map"
        )
    for crystal in (a, b):
        counts = Counter(m.get_chemical_formula() for m in crystal.molecules)
        if any(n > 1 for n in counts.values()):
            raise ValueError(
                "multiple molecules have the same formula; declare their correspondence in site_map"
            )
    if any(
        s.occupancy < 1.0 or s.disorder_group
        for snap in (inputs.snapshot, inputs.target_snapshot)
        for s in snap.sites
    ):
        raise ValueError("unresolved disorder needs an explicit site_map")
    matches = (match_molecules if same_cell else match_molecules_vc)(
        a, b, max_isomorphisms=2
    )
    ids_a = {
        (s.molecule_index, s.local_index): s.site_id for s in inputs.snapshot.sites
    }
    ids_b = {
        (s.molecule_index, s.local_index): s.site_id
        for s in inputs.target_snapshot.sites
    }
    result = {}
    for match in matches:
        left, right = a.molecules[match.idx_a], b.molecules[match.idx_b]
        matcher = GraphMatcher(
            left.get_graph(),
            right.get_graph(),
            node_match=categorical_node_match("symbol", None),
        )
        alternatives = list(islice(matcher.isomorphisms_iter(), 2))
        chosen = dict(enumerate(map(int, match.atom_mapping)))
        if len(alternatives) != 1 or alternatives[0] != chosen:
            raise ValueError(
                "MolCrysKit correspondence is nonunique or not graph-isomorphic; supply site_map"
            )
        for i, j in chosen.items():
            result[ids_a[match.idx_a, i]] = ids_b[match.idx_b, j]
    return result


def correspondence(inputs, args, same_cell):
    """Resolve a common explicit, lineage or unique-graph map for scientific clients."""
    a, b = inputs.snapshot, inputs.target_snapshot
    if args.site_map is not None:
        if not args.site_map:
            raise ValueError("site_map must contain at least one explicit pair")
        mapping, method = args.site_map, "explicit"
    elif a.fingerprint == b.fingerprint:
        mapping, method = (
            {s.site_id: s.site_id for s in a.sites},
            "identical_fingerprint",
        )
    else:
        left, right = dict(a.provenance), dict(b.provenance)
        if (
            right.get("parent_fingerprint") == a.fingerprint
            and "source_to_output" in right
        ):
            mapping, method = right["source_to_output"], "cf0_lineage"
        elif (
            left.get("parent_fingerprint") == b.fingerprint
            and "source_to_output" in left
        ):
            mapping = {v: k for k, v in left["source_to_output"].items()}
            method = "inverse_cf0_lineage"
        elif args.match == "unique_graph":
            mapping, method = _graph_map(inputs, same_cell), "molcryskit_unique_graph"
        else:
            raise ValueError(
                "independent structures need site_map or match='unique_graph'"
            )
    if (
        len(set(mapping.values())) != len(mapping)
        or not set(mapping) <= {s.site_id for s in a.sites}
        or not set(mapping.values()) <= {s.site_id for s in b.sites}
    ):
        raise ValueError(
            "correspondence must be injective and name sites on the declared sides"
        )
    return mapping, method


def _coordinates(source, target, mapping, cell_policy, shared):
    from molcrys_kit.utils.lattice_mic import minimum_image_cartesian

    rows, segments, target_images = [], [], {}
    if source.pbc != target.pbc or not (
        shared or cell_policy == "fractional_source_basis"
    ):
        return rows, segments, target_images
    cell = np.asarray(source.lattice)
    inverse = np.linalg.inv(cell)
    a, b = ({s.site_id: s for s in snap.sites} for snap in (source, target))
    for source_id, target_id in sorted(mapping.items()):
        initial, final = a[source_id], b[target_id]
        # Sharing fractional axes explicitly puts both states in the source cell.
        unwrapped = (np.asarray(final.fractional) - initial.fractional) @ cell
        delta = minimum_image_cartesian(unwrapped, cell, source.pbc)
        image = np.rint((delta - unwrapped) @ inverse).astype(int)
        target_images[target_id] = image
        distance = float(np.linalg.norm(delta))
        rows.append(
            {
                "source_id": source_id,
                "target_id": target_id,
                "distance_A": distance,
                "vector_A": delta.tolist(),
                "target_image": image.tolist(),
            }
        )
        if distance > CELL_MATCH_ATOL_A:
            segments.append(
                {
                    "id": source_id,
                    "kind": "displacement",
                    "start_A": list(initial.cartesian),
                    "end_A": (np.asarray(initial.cartesian) + delta).tolist(),
                }
            )
    return rows, segments, target_images


def _bond_key(bond, names, images):
    left, right = bond.left_site_id, bond.right_site_id
    s = np.asarray(bond.right_image_shift) + images.get(left, 0) - images.get(right, 0)
    forward = names[left], names[right], tuple(s)
    reverse = names[right], names[left], tuple(-s)
    return min(forward, reverse), bond.role


def _contact_key(row, names, images):
    # A ring's members and all participants share a periodic translation.
    # Express each atom in the aligned basis, then divide out that common
    # translation. Pi ring pairs additionally have no preferred direction.
    participants = {}
    for role, member in row["participants"].items():
        participants[role] = sorted(
            (names[site], np.asarray(member["image"]) - images.get(site, 0))
            for site in member["site_ids"]
        )

    def relative(items):
        origin = items[0][1][0][1]
        return tuple(
            (role, tuple((site, tuple(shift - origin)) for site, shift in atoms))
            for role, atoms in items
        )

    if row["kind"] == "pi_stacking":
        rings = [participants["ring1"], participants["ring2"]]
        participants_key = min(
            relative([("ring", rings[0]), ("ring", rings[1])]),
            relative([("ring", rings[1]), ("ring", rings[0])]),
        )
    else:
        participants_key = relative(sorted(participants.items()))
    return row["kind"], row["subtype"], participants_key


def _diff(before, after, key, value, names, images, *, metric):
    buckets = [defaultdict(list), defaultdict(list)]
    for side, records in enumerate((before, after)):
        for row in records:
            buckets[side][key(row, names[side], images[side])].append(value(row))
    removed, added, matched = [], [], []
    for identity in sorted(buckets[0].keys() | buckets[1].keys(), key=str):
        left = sorted(buckets[0][identity], key=metric)
        right = sorted(buckets[1][identity], key=metric)
        kept = min(len(left), len(right))
        removed.extend(left[kept:])
        added.extend(right[kept:])
        matched.extend(
            {"source": a, "target": b, "distance_delta_A": metric(b) - metric(a)}
            for a, b in zip(left, right)
        )
    return {"removed": removed, "added": added, "matched": matched}


def compare(inputs: Inputs, params: CompareOptions) -> Product:
    src, dst = inputs.snapshot, inputs.target_snapshot
    same_cell = bool(
        np.allclose(src.lattice, dst.lattice, atol=CELL_MATCH_ATOL_A, rtol=0)
    )
    cell = {
        "source_A": src.lattice,
        "target_A": dst.lattice,
        "source_volume_A3": src.volume,
        "target_volume_A3": dst.volume,
        "source_pbc": src.pbc,
        "target_pbc": dst.pbc,
        "same_lattice": same_cell,
        "match_tolerance_A": CELL_MATCH_ATOL_A,
        "coordinate_policy": params.cell_policy,
    }
    observed = {
        s: dst.species_counts.get(s, 0) - src.species_counts.get(s, 0)
        for s in src.species_counts.keys() | dst.species_counts.keys()
    }
    composition_delta = {s: count for s, count in observed.items() if count}
    try:
        mapping, method = correspondence(inputs, params, same_cell)
    except ValueError as exc:
        return Product(
            {"reason": str(exc), "cell": cell, "composition_delta": composition_delta},
            status="indeterminate",
        )
    displacements, segments, shifts = _coordinates(
        src, dst, mapping, params.cell_policy, same_cell
    )
    a, b = ({s.site_id: s for s in snap.sites} for snap in (src, dst))
    inverse = {v: k for k, v in mapping.items()}
    names = [
        {s: ("source", s) for s in a},
        {t: ("source", inverse[t]) if t in inverse else ("target", t) for t in b},
    ]
    images = [{}, shifts]
    comparable = src.pbc == dst.pbc and (
        same_cell or params.cell_policy == "fractional_source_basis"
    )
    warnings = []
    if comparable:
        bonds = _diff(
            src.bonds,
            dst.bonds,
            _bond_key,
            lambda x: x.to_dict(),
            names,
            images,
            metric=lambda r: r["distance_A"],
        )
        contacts = {"status": "skipped"}
        if params.include_interactions:
            reports = [
                interactions(Inputs(crystal, snap), InteractionOptions())
                for crystal, snap in ((inputs.crystal, src), (inputs.target, dst))
            ]
            for report in reports:
                warnings.extend(report.warnings)
            if any(report.status != "reported" for report in reports):
                contacts = {
                    "status": "indeterminate",
                    "reason": [r.data.get("reason") for r in reports],
                }
            else:
                contacts = _diff(
                    reports[0].data["contacts"],
                    reports[1].data["contacts"],
                    _contact_key,
                    lambda row: row,
                    names,
                    images,
                    metric=lambda r: r["metrics"]["distance_A"],
                )
                contacts.update(status="compared", criteria=reports[0].data["criteria"])
    else:
        warnings.append(
            "Periodic image or cell correspondence is undeclared. Displacements and periodic-edge diffs are unavailable."
        )
        bonds = {
            "status": "incomparable",
            "source_count": len(src.bonds),
            "target_count": len(dst.bonds),
        }
        contacts = {
            "status": "incomparable" if params.include_interactions else "skipped"
        }
    data = {
        "mapping_method": method,
        "site_map": mapping,
        "cell": cell,
        "composition_delta": composition_delta,
        "unmatched_source": sorted(a.keys() - mapping.keys()),
        "unmatched_target": sorted(b.keys() - inverse.keys()),
        "changes_of_species": [
            {
                "source_id": k,
                "target_id": v,
                "source_element": a[k].symbol,
                "target_element": b[v].symbol,
            }
            for k, v in mapping.items()
            if a[k].symbol != b[v].symbol
        ],
        "displacements": displacements,
        "segments": segments,
        "bonds": bonds,
        "contacts": contacts,
    }
    return Product(data, warnings=list(dict.fromkeys(warnings)))


COMPARE = Capability(
    "compare_structures",
    "Compare crystal revisions",
    "AnalysisReport",
    CompareOptions,
    compare,
    ("molcrys_kit.operations.interpolation.match_molecules",),
    target_required=True,
    data_model=ComparisonReport,
)
