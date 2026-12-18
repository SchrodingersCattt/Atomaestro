"""Periodic cuts resolved from the drawn set of ``(site, image)`` nodes.

Synthetic graphs only. ``_expected_cuts`` is the counting rule written out
independently of the resolver: one cut per (drawn node, oriented canonical
bond) of an extended component whose partner node is not drawn and whose
shift and partner image stay on periodic axes.
"""

from __future__ import annotations

import itertools
import json
import warnings as _warnings
from collections import Counter
from pathlib import Path

import numpy as np
import pytest

from mat_viewer.render.contracts import CameraSpec, ViewSpec
from mat_viewer.render.periodic_fade import (
    PERIODIC_FADE_SOURCE,
    STRICT_CELL_FADE_NOTICE,
    outward_periodic_stubs,
    periodic_fade_scene_eligible,
    periodic_fade_scene_is_strict,
    plotly_periodic_fade_traces,
    resolve_periodic_fade,
)
from mat_viewer.render.periodic_fade_cache import periodic_fade_cache_key
from mat_viewer.render.planning import prepare_render
from mat_viewer.render.publication_assets import (
    build_publication_plan,
    materialise_asset_scene,
)
from mat_viewer.scene.boundary import (
    boundary_scene_eligible,
    resolve_boundary,
    resolve_scene_boundary,
)
from mat_viewer.scene.periodic import source_image_identity

CUBIC = np.diag([3.0, 3.0, 3.0])


def _triclinic():
    a, b, c = 4.0, 5.0, 6.0
    alpha, beta, gamma = np.radians([80.0, 95.0, 105.0])
    c_x = c * np.cos(beta)
    c_y = c * (np.cos(alpha) - np.cos(beta) * np.cos(gamma)) / np.sin(gamma)
    return np.array(
        [
            [a, 0.0, 0.0],
            [b * np.cos(gamma), b * np.sin(gamma), 0.0],
            [c_x, c_y, np.sqrt(c * c - c_x * c_x - c_y * c_y)],
        ]
    )


class Graph:
    """Sites (elem, frac, rank) and bonds (left, right, shift) in a lattice."""

    def __init__(self, lattice, sites, bonds):
        self.lattice = np.asarray(lattice, dtype=float)
        self.sites = sites
        self.bonds = [(int(left), int(right), tuple(shift)) for left, right, shift in bonds]

    @property
    def sources(self):
        return [
            {
                "elem": elem,
                "label": f"{elem}{index}",
                "frac": list(frac),
                "cart": (np.asarray(frac, dtype=float) @ self.lattice).tolist(),
                "_source_index": index,
                "_periodic_component_rank": rank,
            }
            for index, (elem, frac, rank) in enumerate(self.sites)
        ]

    @property
    def records(self):
        out = []
        for left, right, shift in self.bonds:
            vector = (
                np.asarray(self.sites[right][1], dtype=float)
                + np.asarray(shift, dtype=float)
                - np.asarray(self.sites[left][1], dtype=float)
            ) @ self.lattice
            out.append(
                {
                    "left": left,
                    "right": right,
                    "right_image_shift": list(shift),
                    "vector": vector.tolist(),
                    "distance": float(np.linalg.norm(vector)),
                    "role": "covalent",
                }
            )
        return out

    def atom(self, node):
        site, image = node
        elem, frac, _rank = self.sites[site]
        position = np.asarray(frac, dtype=float) + np.asarray(image, dtype=float)
        return {
            "elem": elem,
            "label": f"{elem}{site}{list(image)}",
            "frac": position.tolist(),
            "cart": (position @ self.lattice).tolist(),
            "_source_index": site,
            "_wrapped_frac": tuple(float(v) for v in frac),
        }

    def drawn_bonds(self, nodes):
        index = {node: i for i, node in enumerate(nodes)}
        out = []
        for left, right, shift in self.bonds:
            for (site, image), i in index.items():
                if site != left:
                    continue
                partner = (right, tuple(image[a] + shift[a] for a in range(3)))
                j = index.get(partner)
                if j is None:
                    continue
                out.append(
                    {
                        "i": i,
                        "j": j,
                        "start": self.atom(nodes[i])["cart"],
                        "end": self.atom(nodes[j])["cart"],
                    }
                )
        return out

    def resolve(self, nodes, pbc=(True, True, True), *, with_bonds=True):
        nodes = list(nodes)
        return resolve_boundary(
            [self.atom(node) for node in nodes],
            source_atoms=self.sources,
            bond_records=self.records,
            pbc=pbc,
            drawn_bonds=self.drawn_bonds(nodes) if with_bonds else (),
        )

    def scene(self, nodes, pbc=(True, True, True), *, mode="unit_cell"):
        nodes = list(nodes)
        return {
            "M": self.lattice.tolist(),
            "pbc": tuple(pbc),
            "display_mode": mode,
            "connectivity_rank": max(rank for _e, _f, rank in self.sites),
            "show_hydrogen": True,
            "style": {},
            "draw_atoms": [self.atom(node) for node in nodes],
            "bonds": self.drawn_bonds(nodes),
            "_canonical_source_atoms": self.sources,
            "_canonical_bond_records": self.records,
        }


def _expected_cuts(graph, nodes, pbc=(True, True, True)):
    drawn = set(nodes)
    expected = []
    for left, right, shift in graph.bonds:
        if min(graph.sites[left][2], graph.sites[right][2]) < 1:
            continue
        oriented = [(left, right, shift)]
        if not (left == right and shift == (0, 0, 0)):
            oriented.append((right, left, tuple(-v for v in shift)))
        for source, partner, delta in oriented:
            for site, image in drawn:
                if site != source:
                    continue
                target = (partner, tuple(image[a] + delta[a] for a in range(3)))
                if target in drawn:
                    continue
                if any((delta[a] or target[1][a]) and not pbc[a] for a in range(3)):
                    continue
                expected.append(((site, image), target))
    return expected


def _cut_keys(resolved):
    return [(cut.start_node, cut.partner_node) for cut in resolved.cuts]


def _check_cuts(keys, graph, nodes, pbc=(True, True, True)):
    """The contract every cut list must meet; negative controls break it."""
    drawn = set(nodes)
    assert len(keys) == len(set(keys)), "duplicate cut"
    for _start, partner in keys:
        assert partner not in drawn, "cut toward a drawn partner"
    assert Counter(keys) == Counter(_expected_cuts(graph, nodes, pbc)), "cut set"


def _block(site_count, counts, origin=(0, 0, 0)):
    return [
        (site, (origin[0] + i, origin[1] + j, origin[2] + k))
        for i, j, k in itertools.product(*(range(n) for n in counts))
        for site in range(site_count)
    ]


def _lattice_net(rank_axes, lattice=CUBIC, rank=None):
    """One site bonded to its own image along each axis in ``rank_axes``."""
    bonds = []
    for axis in rank_axes:
        shift = [0, 0, 0]
        shift[axis] = 1
        bonds.append((0, 0, tuple(shift)))
    rank = len(rank_axes) if rank is None else rank
    return Graph(lattice, [("X", (0.0, 0.0, 0.0), rank)], bonds)


def _diatomic_chain(lattice=CUBIC):
    """A at 0 and B at a/2 along a: A-B (0) and B-A (+a)."""
    return Graph(
        lattice,
        [("A", (0.0, 0.2, 0.3), 1), ("B", (0.5, 0.2, 0.3), 1)],
        [(0, 1, (0, 0, 0)), (1, 0, (1, 0, 0))],
    )


# ── counting rule on 1D / 2D / 3D nets ───────────────────────────────────


@pytest.mark.parametrize(
    "axes,counts,expected",
    [
        ((0,), (4, 1, 1), 2),  # a chain segment has two ends
        ((0, 1), (3, 2, 1), 2 * (3 + 2)),  # sheet perimeter
        ((0, 1, 2), (2, 2, 2), 6 * 4),  # four nodes on each of six faces
    ],
)
def test_cut_count_is_the_number_of_missing_oriented_neighbours(axes, counts, expected):
    graph = _lattice_net(axes)
    nodes = _block(1, counts)
    resolved = graph.resolve(nodes)
    assert len(resolved.cuts) == expected
    _check_cuts(_cut_keys(resolved), graph, nodes)
    assert resolved.diagnostics.clean


def test_cut_geometry_starts_on_the_drawn_atom_and_ends_on_the_partner_image():
    graph = _diatomic_chain(_triclinic())
    nodes = [(0, (0, 0, 0)), (1, (0, 0, 0))]
    resolved = graph.resolve(nodes)
    _check_cuts(_cut_keys(resolved), graph, nodes)
    for cut in resolved.cuts:
        start = graph.atom(cut.start_node)["cart"]
        end = graph.atom(cut.partner_node)["cart"]
        assert cut.start == pytest.approx(start)
        assert cut.end == pytest.approx(end)
        assert cut.start_atom_index == nodes.index(cut.start_node)
    assert {cut.partner_node for cut in resolved.cuts} == {(1, (-1, 0, 0)), (0, (1, 0, 0))}


def test_translation_by_a_lattice_vector_translates_the_cuts():
    graph = _diatomic_chain(_triclinic())
    nodes = _block(2, (3, 1, 1))
    base = graph.resolve(nodes)
    vector = (1, 2, -1)
    moved_nodes = [(s, tuple(i[a] + vector[a] for a in range(3))) for s, i in nodes]
    moved = graph.resolve(moved_nodes)
    offset = np.asarray(vector, dtype=float) @ graph.lattice

    def shifted(node):
        return (node[0], tuple(node[1][a] + vector[a] for a in range(3)))

    assert sorted(_cut_keys(moved)) == sorted(
        (shifted(start), shifted(partner)) for start, partner in _cut_keys(base)
    )
    by_key = {(c.start_node, c.partner_node): c for c in base.cuts}
    for cut in moved.cuts:
        old = by_key[(
            (cut.start_node[0], tuple(cut.start_image[a] - vector[a] for a in range(3))),
            (cut.partner_node[0], tuple(cut.partner_image[a] - vector[a] for a in range(3))),
        )]
        assert np.subtract(cut.start, old.start) == pytest.approx(offset)
        assert np.subtract(cut.end, old.end) == pytest.approx(offset)


def test_resolution_is_idempotent_and_order_independent():
    graph = _lattice_net((0, 1, 2))
    nodes = _block(1, (2, 3, 1))
    first = graph.resolve(nodes)
    assert graph.resolve(nodes) == first
    reversed_nodes = list(reversed(nodes))
    assert sorted(_cut_keys(graph.resolve(reversed_nodes))) == sorted(_cut_keys(first))
    # Drawing a node twice adds nothing.
    doubled = graph.resolve(nodes + nodes[:1])
    assert sorted(_cut_keys(doubled)) == sorted(_cut_keys(first))


def test_a_drawn_partner_is_never_cut_even_without_a_drawn_bond():
    graph = _lattice_net((0,))
    nodes = _block(1, (3, 1, 1))
    resolved = graph.resolve(nodes, with_bonds=False)
    assert sorted(cut.partner_node for cut in resolved.cuts) == [(0, (-1, 0, 0)), (0, (3, 0, 0))]


def test_non_periodic_axis_has_no_periodic_neighbour():
    graph = _lattice_net((0, 1, 2))
    nodes = _block(1, (2, 2, 1))
    # All periodic: 2 nodes on each of the four a/b faces, 4 on each c face.
    assert len(graph.resolve(nodes).cuts) == 4 * 2 + 2 * 4
    pbc = (True, True, False)
    resolved = graph.resolve(nodes, pbc=pbc)
    assert len(resolved.cuts) == 4 * 2
    assert all(cut.partner_image[2] == 0 for cut in resolved.cuts)
    _check_cuts(_cut_keys(resolved), graph, nodes, pbc)
    # An image off the home layer along the open axis has no periodic
    # neighbours at all (its partners would sit at that image too).
    assert graph.resolve([(0, (0, 0, 1))], pbc=pbc).cuts == ()


def test_rank_zero_fragment_never_cuts_and_reports_missing_partners():
    graph = Graph(
        CUBIC,
        [("C", (0.9, 0.5, 0.5), 0), ("O", (0.2, 0.5, 0.5), 0)],
        [(0, 1, (1, 0, 0))],
    )
    half = graph.resolve([(0, (0, 0, 0))])
    assert half.cuts == ()
    assert half.diagnostics.incomplete_finite_bonds == (
        ((0, (0, 0, 0)), (1, (1, 0, 0))),
    )
    whole = graph.resolve([(0, (0, 0, 0)), (1, (1, 0, 0))])
    assert whole.cuts == ()
    assert whole.diagnostics.clean


def test_mixed_scene_follows_three_policies_independently():
    graph = Graph(
        CUBIC,
        [
            ("F", (0.0, 0.0, 0.0), 3),  # framework node
            ("C", (0.5, 0.5, 0.45), 0),  # molecule
            ("O", (0.5, 0.5, 0.85), 0),
            ("K", (0.25, 0.75, 0.5), 0),  # isolated ion, no bonds
        ],
        [(0, 0, (1, 0, 0)), (0, 0, (0, 1, 0)), (0, 0, (0, 0, 1)), (1, 2, (0, 0, 0))],
    )
    nodes = [(0, (0, 0, 0)), (1, (0, 0, 0)), (2, (0, 0, 0)), (3, (0, 0, 0))]
    resolved = graph.resolve(nodes)
    assert len(resolved.cuts) == 6
    assert {cut.start_source_index for cut in resolved.cuts} == {0}
    assert (3, (0, 0, 0)) in resolved.drawn_node_set()
    assert resolved.diagnostics.clean
    _check_cuts(_cut_keys(resolved), graph, nodes)
    # Dropping the O atom: the framework is unchanged, the molecule reports.
    partial = graph.resolve(nodes[:2] + nodes[3:])
    assert sorted(_cut_keys(partial)) == sorted(_cut_keys(resolved))
    assert partial.diagnostics.incomplete_finite_bonds == (
        ((1, (0, 0, 0)), (2, (0, 0, 0))),
    )


def test_unidentified_atoms_and_malformed_records_are_reported():
    graph = _lattice_net((0,))
    atoms = [graph.atom((0, (0, 0, 0))), {"elem": "X", "cart": [9.0, 9.0, 9.0]}]
    atoms[1]["_source_index"] = 7
    records = graph.records + [{"left": 0}]
    resolved = resolve_boundary(
        atoms, source_atoms=graph.sources, bond_records=records, pbc=(True,) * 3
    )
    assert resolved.diagnostics.unidentified_atom_indices == (1,)
    assert resolved.diagnostics.unresolved_record_indices == (1,)
    assert len(resolved.cuts) == 2


def test_unkeyed_drawn_bond_covers_a_cut_by_cartesian_match():
    graph = _lattice_net((0,))
    nodes = [(0, (0, 0, 0))]
    atoms = [graph.atom(node) for node in nodes] + [{"elem": "X", "cart": [3.0, 0.0, 0.0]}]
    bonds = [{"i": 0, "j": 1, "start": atoms[0]["cart"], "end": [3.0, 0.0, 0.0]}]
    resolved = resolve_boundary(
        atoms,
        source_atoms=graph.sources,
        bond_records=graph.records,
        pbc=(True,) * 3,
        drawn_bonds=bonds,
    )
    assert [cut.partner_node for cut in resolved.cuts] == [(0, (-1, 0, 0))]


def test_payload_is_plain_json():
    graph = _diatomic_chain()
    resolved = graph.resolve([(0, (0, 0, 0))])
    payload = json.loads(json.dumps(resolved.to_payload()))
    assert len(payload["cuts"]) == len(resolved.cuts) == 2
    assert payload["drawn_nodes"] == [{"node": [0, [0, 0, 0]], "atom_indices": [0]}]


# ── negative controls ────────────────────────────────────────────────────


@pytest.mark.parametrize("corruption", ["drop", "drawn_partner", "duplicate"])
def test_negative_controls_fail_the_cut_contract(corruption):
    graph = _lattice_net((0, 1))
    nodes = _block(1, (2, 2, 1))
    keys = _cut_keys(graph.resolve(nodes))
    _check_cuts(keys, graph, nodes)
    if corruption == "drop":
        keys = keys[1:]
    elif corruption == "drawn_partner":
        keys = keys + [(nodes[0], nodes[1])]
    else:
        keys = keys + keys[:1]
    with pytest.raises(AssertionError):
        _check_cuts(keys, graph, nodes)


# ── scene accessor and render wrapper ────────────────────────────────────


def test_scene_accessor_matches_the_render_stubs_in_every_mode():
    graph = _diatomic_chain()
    nodes = _block(2, (2, 1, 1))
    for mode in ("unit_cell", "formula_unit", "asymmetric_unit", "cluster", "slab"):
        scene = graph.scene(nodes, mode=mode)
        resolved = resolve_scene_boundary(scene)
        stubs = outward_periodic_stubs(scene)
        assert len(stubs) == len(resolved.cuts) == 2, mode
        assert plotly_periodic_fade_traces(scene, {"fade_periodic_bonds": True}), mode


def test_scene_gate_and_cache_key_stay_empty_without_an_extended_component():
    graph = Graph(
        CUBIC,
        [("C", (0.9, 0.5, 0.5), 0), ("O", (0.2, 0.5, 0.5), 0)],
        [(0, 1, (1, 0, 0))],
    )
    finite = graph.scene([(0, (0, 0, 0))])
    assert not boundary_scene_eligible(finite)
    assert not periodic_fade_scene_eligible(finite)
    assert periodic_fade_cache_key({"fade_periodic_bonds": True}, finite) == ()
    # The finite fragment diagnostic is still reported by the accessor.
    assert resolve_scene_boundary(finite).diagnostics.incomplete_finite_bonds
    assert not boundary_scene_eligible({"draw_atoms": []})

    chain = _diatomic_chain().scene([(0, (0, 0, 0))], mode="cluster")
    assert periodic_fade_scene_eligible(chain)
    assert periodic_fade_cache_key({"fade_periodic_bonds": True}, chain) != ()
    open_axes = dict(chain, pbc=(False, False, False))
    assert periodic_fade_cache_key({"fade_periodic_bonds": True}, open_axes) == ()


# ── regressions on the bundled NaCl fixture (a = 5.64 A, 8-site cell) ────

NACL = Path(__file__).parents[1] / "fixtures" / "structures" / "synthetic_nacl.cif"


def _nacl(counts=(1, 1, 1), *, strict=False):
    view = ViewSpec(display="unit_cell", include_boundary_replicas=not strict)
    return materialise_asset_scene(NACL, view=view, supercell=counts)


def _face_counts(scene):
    """Stub count per outward direction, as (axis, sign)."""
    inverse = np.linalg.inv(np.asarray(scene["M"], dtype=float))
    counts = Counter()
    for stub in outward_periodic_stubs(scene):
        delta = (np.asarray(stub.end) - np.asarray(stub.start)) @ inverse
        axis = int(np.argmax(np.abs(delta)))
        counts[(axis, int(np.sign(delta[axis])))] += 1
    return counts


def _identities(scene):
    sources = scene["_canonical_source_atoms"]
    return [
        source_image_identity(atom, sources, index)
        for index, atom in enumerate(scene["draw_atoms"])
    ]


@pytest.mark.parametrize(
    "counts,atoms,bonds,faces",
    [
        # Closed cell: a 3x3x3 grid of half-cell points; 9 sites per face,
        # each with one undrawn outward neighbour.
        ((1, 1, 1), 27, 54, (9, 9, 9)),
        # Closed 4x1x1 block: 9 x 3 x 3 grid. a faces hold 3x3 sites, b and
        # c faces 9x3. Bonds: 8x3x3 along a + 9x2x3 along b + 9x3x2 along c.
        ((4, 1, 1), 81, 180, (9, 27, 27)),
        ((2, 2, 2), 125, 300, (25, 25, 25)),
    ],
)
def test_repeated_block_is_closed_and_cut_on_all_six_faces(counts, atoms, bonds, faces):
    scene = _nacl(counts)
    assert len(scene["draw_atoms"]) == atoms
    identities = _identities(scene)
    assert None not in identities and len(set(identities)) == atoms
    frac = np.asarray([atom["frac"] for atom in scene["draw_atoms"]], dtype=float)
    assert frac.min(axis=0) == pytest.approx([0.0, 0.0, 0.0])
    assert frac.max(axis=0) == pytest.approx(list(counts))
    assert len(scene["bonds"]) == bonds
    by_face = _face_counts(scene)
    for axis in range(3):
        assert by_face[(axis, -1)] == by_face[(axis, 1)] == faces[axis]
    assert sum(by_face.values()) == 2 * sum(faces)


@pytest.mark.parametrize("counts,faces", [((1, 1, 1), (4, 4, 4)), ((4, 1, 1), (4, 16, 16))])
def test_strict_cell_and_block_stay_strict_and_cut_both_sides(counts, faces):
    # Resolver cuts, independent of the fade switch. They are drawn only with
    # an explicit fade_periodic_bonds=True (see the switch tests below).
    scene = _nacl(counts, strict=True)
    # Strict: only the 8 home sites per cell, no closing copies.
    assert len(scene["draw_atoms"]) == 8 * int(np.prod(counts))
    frac = np.asarray([atom["frac"] for atom in scene["draw_atoms"]], dtype=float)
    assert frac.max(axis=0) == pytest.approx([n - 0.5 for n in counts])
    by_face = _face_counts(scene)
    for axis in range(3):
        # Sites at 0 cut toward -1/2, sites at n - 1/2 toward n.
        assert by_face[(axis, -1)] == by_face[(axis, 1)] == faces[axis]


@pytest.mark.parametrize("mode", ["asymmetric_unit", "cluster", "formula_unit"])
def test_fade_applies_outside_unit_cell_views(mode):
    view = ViewSpec(display=mode)
    scene = materialise_asset_scene(NACL, view=view)
    resolved = resolve_scene_boundary(scene)
    # Whatever this mode draws, every missing neighbour of an extended site
    # is cut exactly once and no drawn partner is cut.
    drawn = resolved.drawn_node_set()
    assert resolved.cuts
    assert all(cut.partner_node not in drawn for cut in resolved.cuts)
    keys = [(cut.start_node, cut.partner_node) for cut in resolved.cuts]
    assert len(keys) == len(set(keys))
    assert len(outward_periodic_stubs(scene)) == len(resolved.cuts)


# ── fade switch: unset is off for a strict cell, with one notice ─────────

def _plan(scene, fade):
    centre = np.mean([atom["cart"] for atom in scene["draw_atoms"]], axis=0)
    camera = CameraSpec(
        position=tuple(float(v) for v in centre + np.array([14.0, 11.0, 9.0])),
        target=tuple(float(v) for v in centre),
        up=(0.0, 0.0, 1.0),
        projection="orthographic",
        ortho_scale=16.0,
        near=0.1,
        far=200.0,
    )
    render = {"width": 120, "height": 100, "show_cell": False}
    if fade is not None:
        render["fade_periodic_bonds"] = fade
    return prepare_render(scene, camera=camera, render=render)


def _plan_stubs(plan):
    return {
        (primitive.metadata or {}).get(PERIODIC_FADE_SOURCE)
        for viewport in plan.viewports
        for primitive in viewport.primitives
        if (primitive.metadata or {}).get(PERIODIC_FADE_SOURCE)
    }


def _notices(plan):
    return [warning for warning in plan.warnings if warning == STRICT_CELL_FADE_NOTICE]


@pytest.mark.parametrize(
    "counts,strict,fade,cuts,stubs,notices",
    [
        # Strict cell: unset is off and says so once; explicit choices win.
        ((1, 1, 1), True, None, 24, 0, 1),
        ((1, 1, 1), True, True, 24, 24, 0),
        ((1, 1, 1), True, False, 24, 0, 0),
        # A strict block stays strict, so its default is off as well.
        ((4, 1, 1), True, None, 72, 0, 1),
        ((4, 1, 1), True, True, 72, 72, 0),
        # Ordinary (closed) scenes: unset is on, no notice.
        ((1, 1, 1), False, None, 54, 54, 0),
        ((4, 1, 1), False, None, 126, 126, 0),
        ((1, 1, 1), False, False, 54, 0, 0),
    ],
)
def test_fade_switch_default_depends_on_strict_cells(
    counts, strict, fade, cuts, stubs, notices
):
    scene = _nacl(counts, strict=strict)
    assert periodic_fade_scene_is_strict(scene) is strict
    # The resolver's cuts do not depend on the switch.
    assert len(resolve_scene_boundary(scene).cuts) == cuts
    plan = _plan(scene, fade)
    assert len(_plan_stubs(plan)) == stubs
    assert len(_notices(plan)) == notices


def test_strict_finite_molecule_gets_no_notice():
    graph = Graph(
        CUBIC,
        [("C", (0.9, 0.5, 0.5), 0), ("O", (0.2, 0.5, 0.5), 0)],
        [(0, 1, (1, 0, 0))],
    )
    scene = graph.scene([(0, (0, 0, 0)), (1, (1, 0, 0))])
    scene["unit_cell_boundary_replicas"] = False
    switch = resolve_periodic_fade(None, scene, with_notice=True)
    assert switch.enabled is False and switch.notice is None
    assert _notices(_plan(scene, None)) == []


def test_fade_cache_key_follows_the_resolved_switch():
    strict = _nacl(strict=True)
    assert periodic_fade_cache_key({}, strict) == ()
    assert periodic_fade_cache_key({"fade_periodic_bonds": None}, strict) == ()
    assert periodic_fade_cache_key({"fade_periodic_bonds": True}, strict) != ()
    closed = _nacl()
    assert periodic_fade_cache_key({}, closed) != ()
    assert periodic_fade_cache_key({"fade_periodic_bonds": False}, closed) == ()


def test_legacy_plotly_traces_follow_the_switch_silently():
    # The trace builder also runs in the Dash render worker; the notice is
    # reported by the legacy CLI and the app banner instead.
    strict = _nacl(strict=True)
    with _warnings.catch_warnings():
        _warnings.simplefilter("error")
        assert plotly_periodic_fade_traces(strict, {}) == []
        assert plotly_periodic_fade_traces(strict, {"fade_periodic_bonds": True})
        assert plotly_periodic_fade_traces(strict, {"fade_periodic_bonds": False}) == []
        assert plotly_periodic_fade_traces(_nacl(), {})


def test_notice_counts_only_visible_cuts():
    strict = _nacl(strict=True)
    assert resolve_periodic_fade(None, strict, with_notice=True).notice
    # Every start hidden: no stub would be drawn, so no notice.
    hidden = resolve_periodic_fade(
        None, strict, with_notice=True, visible_atom_indices=set()
    )
    assert hidden.enabled is False and hidden.notice is None


def test_publication_assets_without_molecule_completion_are_strict():
    plan = build_publication_plan(NACL, complete_molecules=False)
    assert _notices(plan) == [STRICT_CELL_FADE_NOTICE]
    assert not _plan_stubs(plan)
    explicit = build_publication_plan(
        NACL, complete_molecules=False, render={"fade_periodic_bonds": True}
    )
    assert _notices(explicit) == []
    assert len(_plan_stubs(explicit)) == 24
