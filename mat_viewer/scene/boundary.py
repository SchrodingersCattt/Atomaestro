"""Periodic boundary resolution on the drawn set of ``(site, image)`` nodes.

The periodic bond graph has one node per ``(source site, integer image)``
pair and one edge per canonical MolCrysKit ``BondRecord`` placed at every
image. A scene draws a finite set ``D`` of those nodes, whatever display
mode, repeat, crop or slab produced it. This module derives the boundary of
``D`` from that set alone. It does not test atoms against a cell, and it
does not know about display modes.

Rule, per connected component of the quotient graph:

* periodic rank >= 1 (chain, layer, framework): every canonical bond from a
  drawn node ``(s, n)`` to ``(p, n + shift)`` whose partner node is not in
  ``D``, and that no drawn bond already covers, is one **cut**. A partner
  that is drawn never yields a cut. A shift with a non-zero component along
  a non-periodic axis (``pbc`` false), or a partner image other than 0
  along such an axis, is not a periodic neighbour and never yields a cut.
* periodic rank 0 (finite molecule or molecular ion): never a cut. A drawn
  node whose bonded partner node is not drawn is reported in
  :attr:`BoundaryDiagnostics.incomplete_finite_bonds`; completing the
  fragment is the job of the display mode or transform that drew it.
* isolated sites have no bonds and therefore no cuts.

Node identity is :func:`~mat_viewer.scene.periodic.source_image_identity`
and the records are expressed in the same frame by
:func:`~mat_viewer.scene.periodic.display_bond_records`, the pair already
used by bond lifting. Visibility (hidden hydrogens, ``_render_visible``,
``show_minor``, atom-group opacity) is a render policy and is not applied
here: the resolved cuts are style-independent topology. Renderers filter
them with the ordinary two-endpoint rule (``render/periodic_fade.py``).

The results are immutable. :func:`resolve_scene_boundary` is the public
accessor for a scene; :meth:`ResolvedBoundary.to_payload` gives plain JSON
data for viewers that need the same sites, bonds and cuts.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

Node = tuple[int, tuple[int, int, int]]

# Cartesian tolerance (Å) for matching a drawn bond without topological
# identity against a cut end. Same value the fade module used before the
# resolver existed.
DRAWN_BOND_MATCH_TOL_A = 1e-3

__all__ = [
    "BoundaryCut",
    "BoundaryDiagnostics",
    "DRAWN_BOND_MATCH_TOL_A",
    "ResolvedBoundary",
    "boundary_scene_eligible",
    "resolve_boundary",
    "resolve_scene_boundary",
    "scene_pbc",
]


@dataclass(frozen=True)
class BoundaryCut:
    """One canonical bond leaving the drawn set of an extended component.

    ``start`` is the drawn atom's centre and ``end`` is ``start`` plus the
    canonical bond vector, i.e. where the undrawn partner node sits.
    ``start_atom_indices`` lists every drawn atom carrying the start node
    (normally one); ``start_atom_index`` is the first. ``partner_atom_index``
    is a drawn atom of the partner *site* standing in for the undrawn
    partner node (``None`` when the site is not drawn at any image; the
    canonical source atom then stands in). ``partner_stand_in_indices``
    lists every drawn atom of the partner site.
    """

    start: tuple[float, float, float]
    end: tuple[float, float, float]
    start_atom_index: int
    start_source_index: int
    partner_source_index: int
    start_image: tuple[int, int, int]
    partner_image: tuple[int, int, int]
    partner_atom_index: int | None = None
    start_atom_indices: tuple[int, ...] = ()
    partner_stand_in_indices: tuple[int, ...] = ()

    @property
    def start_node(self) -> Node:
        return (self.start_source_index, self.start_image)

    @property
    def partner_node(self) -> Node:
        return (self.partner_source_index, self.partner_image)


@dataclass(frozen=True)
class BoundaryDiagnostics:
    """What the resolver could not or would not turn into cuts.

    ``incomplete_finite_bonds``: ``(drawn node, undrawn partner node)`` of a
    rank-0 component, i.e. a finite molecule drawn without all of its
    bonded atoms. ``unidentified_atom_indices``: drawn atoms without a
    ``(source, image)`` identity. ``unresolved_record_indices``: canonical
    records that are malformed or whose sites have no known component rank.
    """

    incomplete_finite_bonds: tuple[tuple[Node, Node], ...] = ()
    unidentified_atom_indices: tuple[int, ...] = ()
    unresolved_record_indices: tuple[int, ...] = ()

    @property
    def clean(self) -> bool:
        return not (
            self.incomplete_finite_bonds
            or self.unidentified_atom_indices
            or self.unresolved_record_indices
        )


@dataclass(frozen=True)
class ResolvedBoundary:
    """Drawn nodes, cuts and diagnostics for one drawn atom list."""

    # ``(node, drawn atom indices)`` in first-drawn order.
    drawn_nodes: tuple[tuple[Node, tuple[int, ...]], ...] = ()
    cuts: tuple[BoundaryCut, ...] = ()
    diagnostics: BoundaryDiagnostics = field(default_factory=BoundaryDiagnostics)

    def drawn_node_set(self) -> frozenset[Node]:
        return frozenset(node for node, _indices in self.drawn_nodes)

    def to_payload(self) -> dict[str, Any]:
        """Plain JSON-compatible data for viewers (lists and numbers only)."""

        def node(value: Node) -> list[Any]:
            return [int(value[0]), [int(v) for v in value[1]]]

        return {
            "drawn_nodes": [
                {"node": node(n), "atom_indices": [int(i) for i in indices]}
                for n, indices in self.drawn_nodes
            ],
            "cuts": [
                {
                    "start_node": node(cut.start_node),
                    "partner_node": node(cut.partner_node),
                    "start": [float(v) for v in cut.start],
                    "end": [float(v) for v in cut.end],
                    "start_atom_index": int(cut.start_atom_index),
                    "partner_atom_index": (
                        None
                        if cut.partner_atom_index is None
                        else int(cut.partner_atom_index)
                    ),
                }
                for cut in self.cuts
            ],
            "diagnostics": {
                "incomplete_finite_bonds": [
                    [node(a), node(b)]
                    for a, b in self.diagnostics.incomplete_finite_bonds
                ],
                "unidentified_atom_indices": list(
                    self.diagnostics.unidentified_atom_indices
                ),
                "unresolved_record_indices": list(
                    self.diagnostics.unresolved_record_indices
                ),
            },
        }


def _integer_triplet(value: Any) -> tuple[int, int, int] | None:
    try:
        values = tuple(int(component) for component in value)
    except (TypeError, ValueError):
        return None
    if len(values) != 3:
        return None
    return values  # type: ignore[return-value]


def scene_pbc(scene: Mapping[str, Any]) -> tuple[bool, bool, bool]:
    """Periodic axes of ``scene``.

    ``build_bundle_scene`` scenes omit ``pbc``; a lattice then implies the
    CIF/default all-periodic fallback used elsewhere in the CLI.
    """
    raw = scene.get("pbc")
    if raw is None:
        return (True, True, True) if scene.get("M") is not None else (False, False, False)
    try:
        values = tuple(bool(component) for component in raw)
    except TypeError:
        return (False, False, False)
    if len(values) != 3:
        return (False, False, False)
    return values  # type: ignore[return-value]


def _scene_has_extended_component(scene: Mapping[str, Any]) -> bool:
    """Scene-level rank gate: MolCrysKit's report, else the per-site stamps."""
    rank = scene.get("connectivity_rank")
    if rank is not None:
        try:
            return int(rank) >= 1
        except (TypeError, ValueError):
            return False
    for atom in scene.get("_canonical_source_atoms") or ():
        try:
            if int(atom.get("_periodic_component_rank", 0) or 0) >= 1:
                return True
        except (AttributeError, TypeError, ValueError):
            continue
    return False


def boundary_scene_eligible(scene: Mapping[str, Any]) -> bool:
    """Whether ``scene`` can have any cut, for any drawn set or style.

    Requires a lattice, a periodic axis, canonical bond records and an
    extended (rank >= 1) component. Cheap: no graph walk.
    """
    return (
        scene.get("M") is not None
        and any(scene_pbc(scene))
        and bool(scene.get("_canonical_bond_records"))
        and _scene_has_extended_component(scene)
    )


def _component_ranks(
    source_atoms: Sequence[Mapping[str, Any]],
    atoms: Sequence[Mapping[str, Any]],
) -> dict[int, int]:
    """Per-site component rank stamped by scene assembly.

    Canonical source atoms win; drawn atoms that still carry the stamp fill
    gaps. A site without a stamp has no known rank.
    """
    keyed: list[tuple[Any, Mapping[str, Any]]] = list(enumerate(source_atoms))
    keyed += [(atom.get("_source_index"), atom) for atom in atoms]
    ranks: dict[int, int] = {}
    for source, atom in keyed:
        try:
            ranks.setdefault(int(source), int(atom["_periodic_component_rank"]))
        except (KeyError, TypeError, ValueError):
            continue
    return ranks


def _identities(
    atoms: Sequence[Mapping[str, Any]],
    source_atoms: Sequence[Mapping[str, Any]],
) -> list[Node | None]:
    from .periodic import source_image_identity

    if not source_atoms:
        return [None] * len(atoms)
    sources = list(source_atoms)
    out: list[Node | None] = []
    for index, atom in enumerate(atoms):
        try:
            out.append(source_image_identity(dict(atom), sources, index))
        except (TypeError, ValueError):
            out.append(None)
    return out


def resolve_boundary(
    atoms: Sequence[Mapping[str, Any]],
    *,
    source_atoms: Sequence[Mapping[str, Any]],
    bond_records: Sequence[Mapping[str, Any]],
    pbc: Iterable[bool],
    component_ranks: Mapping[int, int] | None = None,
    drawn_bonds: Sequence[Mapping[str, Any]] = (),
) -> ResolvedBoundary:
    """Resolve drawn nodes, cuts and diagnostics for ``atoms``.

    ``bond_records`` must already be in the ``source_image_identity`` frame
    (see :func:`~mat_viewer.scene.periodic.display_bond_records`).
    ``component_ranks`` maps a source site to its periodic component rank;
    when omitted it is read from the ``_periodic_component_rank`` stamps.
    ``drawn_bonds`` are the scene's bond dicts (``i``, ``j``, ``start``,
    ``end``); a cut is never emitted for an oriented pair they cover.
    """
    periodic = tuple(bool(value) for value in pbc)
    if len(periodic) != 3:
        raise ValueError("pbc must have three entries")
    if component_ranks is None:
        component_ranks = _component_ranks(source_atoms, atoms)
    identities = _identities(atoms, source_atoms)

    node_atoms: dict[Node, list[int]] = {}
    by_source: dict[int, list[int]] = {}
    unidentified: list[int] = []
    for index, identity in enumerate(identities):
        if identity is None:
            unidentified.append(index)
            continue
        node_atoms.setdefault(identity, []).append(index)
        by_source.setdefault(identity[0], []).append(index)
    drawn = set(node_atoms)

    # A drawn bond covers its oriented node pair. Cartesian matching is only
    # the fallback for drawn bonds whose endpoints carry no identity.
    covered: set[tuple[int, tuple[int, int, int], int, tuple[int, int, int]]] = set()
    unkeyed_ends: dict[int, list[np.ndarray]] = {}
    for bond in drawn_bonds:
        try:
            i = int(bond.get("i", -1))
            j = int(bond.get("j", -1))
        except (TypeError, ValueError):
            continue
        if "start" not in bond or "end" not in bond:
            continue
        if 0 <= i < len(atoms) and 0 <= j < len(atoms):
            key_i, key_j = identities[i], identities[j]
            if key_i is not None and key_j is not None:
                covered.add((*key_i, *key_j))
                covered.add((*key_j, *key_i))
                continue
        unkeyed_ends.setdefault(i, []).append(np.asarray(bond["end"], dtype=float))
        unkeyed_ends.setdefault(j, []).append(np.asarray(bond["start"], dtype=float))

    unresolved: list[int] = []
    neighbours: list[tuple[int, int, tuple[int, int, int], np.ndarray, bool]] = []
    for record_index, record in enumerate(bond_records):
        try:
            left = int(record["left"])
            right = int(record["right"])
            vector = np.asarray(record["vector"], dtype=float)
        except (KeyError, TypeError, ValueError):
            unresolved.append(record_index)
            continue
        shift = _integer_triplet(record.get("right_image_shift"))
        if shift is None or vector.shape != (3,) or not np.all(np.isfinite(vector)):
            unresolved.append(record_index)
            continue
        if left not in component_ranks or right not in component_ranks:
            unresolved.append(record_index)
            continue
        extended = min(component_ranks[left], component_ranks[right]) >= 1
        neighbours.append((left, right, shift, vector, extended))
        if not (left == right and shift == (0, 0, 0)):
            neighbours.append(
                (right, left, (-shift[0], -shift[1], -shift[2]), -vector, extended)
            )

    cuts: list[BoundaryCut] = []
    incomplete: list[tuple[Node, Node]] = []
    seen: set[tuple[int, tuple[int, int, int], int, tuple[int, int, int]]] = set()
    for source, partner, shift, vector, extended in neighbours:
        # A non-periodic axis has no neighbouring image.
        if any(shift[axis] and not periodic[axis] for axis in range(3)):
            continue
        for drawn_index in by_source.get(source, ()):
            start_node = identities[drawn_index]
            assert start_node is not None
            image = start_node[1]
            partner_image = (
                image[0] + shift[0],
                image[1] + shift[1],
                image[2] + shift[2],
            )
            # A partner outside the home image along a non-periodic axis is
            # not a periodic neighbour either (the scene should not draw
            # such images, but a caller may flip ``pbc`` on a built scene).
            if any(partner_image[axis] and not periodic[axis] for axis in range(3)):
                continue
            key = (source, image, partner, partner_image)
            if key in seen:
                continue
            seen.add(key)
            if (partner, partner_image) in drawn or key in covered:
                continue
            if not extended:
                incomplete.append((start_node, (partner, partner_image)))
                continue
            start = np.asarray(atoms[drawn_index].get("cart"), dtype=float)
            if start.shape != (3,) or not np.all(np.isfinite(start)):
                continue
            end = start + vector
            if any(
                float(np.linalg.norm(point - end)) < DRAWN_BOND_MATCH_TOL_A
                for index in node_atoms[start_node]
                for point in unkeyed_ends.get(index, ())
            ):
                continue
            stand_ins = tuple(by_source.get(partner, ()))
            cuts.append(
                BoundaryCut(
                    start=(float(start[0]), float(start[1]), float(start[2])),
                    end=(float(end[0]), float(end[1]), float(end[2])),
                    start_atom_index=int(drawn_index),
                    start_source_index=int(source),
                    partner_source_index=int(partner),
                    start_image=image,
                    partner_image=partner_image,
                    partner_atom_index=stand_ins[0] if stand_ins else None,
                    start_atom_indices=tuple(node_atoms[start_node]),
                    partner_stand_in_indices=stand_ins,
                )
            )

    return ResolvedBoundary(
        drawn_nodes=tuple((node, tuple(indices)) for node, indices in node_atoms.items()),
        cuts=tuple(cuts),
        diagnostics=BoundaryDiagnostics(
            incomplete_finite_bonds=tuple(incomplete),
            unidentified_atom_indices=tuple(unidentified),
            unresolved_record_indices=tuple(unresolved),
        ),
    )


def scene_records_in_display_frame(
    scene: Mapping[str, Any],
) -> list[Mapping[str, Any]]:
    """Canonical records in the ``source_image_identity`` frame of ``scene``."""
    from .periodic import display_bond_records

    sources = list(scene.get("_canonical_source_atoms") or [])
    records = list(scene.get("_canonical_bond_records") or [])
    if not sources or not records:
        return records
    # Match scene assembly: a stored-site origin rewrites the shift, and a
    # strict unit cell does too when that stamp is absent.
    strict_cell = str(scene.get("display_mode") or "") == "unit_cell" and not bool(
        scene.get("unit_cell_boundary_replicas", True)
    )
    return display_bond_records(sources, records, strict_cell=strict_cell)


def resolve_scene_boundary(
    scene: Mapping[str, Any],
    *,
    atoms: Sequence[Mapping[str, Any]] | None = None,
) -> ResolvedBoundary:
    """Resolve the periodic boundary of what ``scene`` draws.

    ``atoms`` defaults to ``scene["draw_atoms"]`` (or ``scene["atoms"]``);
    pass a render-tagged copy with the same order to keep indices aligned.
    A scene that fails :func:`boundary_scene_eligible` still reports its
    drawn nodes and diagnostics but has no cuts. The result is computed on
    every call and is not cached on the scene.
    """
    if atoms is None:
        atoms = scene.get("draw_atoms") or scene.get("atoms") or []
    sources = list(scene.get("_canonical_source_atoms") or [])
    resolved = resolve_boundary(
        list(atoms),
        source_atoms=sources,
        bond_records=scene_records_in_display_frame(scene),
        pbc=scene_pbc(scene),
        component_ranks=_component_ranks(sources, list(atoms)),
        drawn_bonds=list(scene.get("bonds") or []),
    )
    if not boundary_scene_eligible(scene):
        # Drawn nodes and finite-fragment diagnostics stay meaningful.
        resolved = replace(resolved, cuts=())
    return resolved
