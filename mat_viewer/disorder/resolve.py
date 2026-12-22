"""Resolve alternatives once, at load.

CIF tags are taken as written. Partial sites without a PART are grouped by
geometry: sites that cannot both be occupied belong to different alternatives,
and each alternative is the choice that keeps the most chemically sensible
bonds. Element names enter only through radii and the metal flag.
"""

from __future__ import annotations

from typing import Any, Sequence

import numpy as np

from .model import RECORD_KEY, occupancy, part_number, tag_record
from .score import Lengths, strain_terms

_OCC_TOLERANCE = 0.02
# Below this fraction of the covalent-radius sum two sites are one site.
_CLASH_FRACTION = 0.7
# Sites this small (by covalent radius) make wide angles, and two of them with
# no common bonded neighbour cannot be closer than the contact distance.
_LIGHT_RADIUS_A = 0.5
_LIGHT_CONTACT_A = 1.6
# Narrowest angle two simultaneous neighbours of a non-metal centre make.
_MIN_ANGLE_LIGHT_DEG = 80.0
_MIN_ANGLE_DEG = 70.0
# Narrowest angle between two simultaneous neighbours of a non-metal centre that
# is certainly there. Above the 70.5 degrees two interpenetrating tetrahedra can
# reach, below the 90 degrees of an octahedron or a four-membered ring.
_MIN_ANGLE_CENTRE_DEG = 78.0
# A three-membered ring is a real bond at the far end of a 60 degree angle.
_RING_BOND_RATIOS = (0.92, 1.04)
_RING_ANGLES_DEG = (55.0, 66.0)
# Search bounds: exact nodes per class and per load, local-search trials.
_EXACT_LIMIT = 64
_NODE_LIMIT = 60_000
_TOTAL_NODE_LIMIT = 600_000
_TRIAL_LIMIT = 1_500
_MAX_ALTERNATIVES = 6
_SAME_PLACE_A = 0.1
# Two groupings that draw different bonds and score closer than this (in units
# of one ideal bond) are reported as ambiguous.
_TIE_MARGIN = 1.0
# Bonds within this fraction of the covalent-radius sum are equally credible.
_BOND_TOLERANCE = 0.15
# Inside that band a gentle preference for the ideal length settles ties.
_BOND_SLOPE = 0.5


def resolve(atoms: Sequence[dict[str, Any]], lattice) -> int:
    """Write the disorder record of every atom that has alternatives.

    ``lattice`` has the cell vectors as rows. Returns the number of atoms that
    were grouped by inference (their CIF tags do not separate them). Those are
    also marked ``is_disordered``.
    """
    for atom in atoms:
        assembly, alternative, provenance = tag_record(atom)
        atom.pop(RECORD_KEY, None)
        if alternative is not None:
            atom[RECORD_KEY] = {
                "assembly": assembly,
                "alternative": alternative,
                "provenance": provenance,
            }
    if lattice is None:
        return 0
    lattice = np.asarray(lattice, dtype=float)
    _split_overlapping_images(atoms, lattice)
    pool = [
        index
        for index, atom in enumerate(atoms)
        if occupancy(atom) < 0.999 and part_number(atom.get("dg")) == 0
    ]
    if len(pool) < 2:
        return 0
    geometry = _Geometry(atoms, lattice, pool)
    budget = [_TOTAL_NODE_LIMIT]
    count = 0
    for number, members in enumerate(geometry.assemblies()):
        count += _assign(atoms, geometry, members, f"site{number}", budget)
    return count


def _split_overlapping_images(atoms, lattice) -> None:
    """Separate symmetry images of one CIF PART that occupy the same space.

    A positive PART may bond to its symmetry equivalents, which is right when
    an image completes the molecule and wrong when it lies on top of it. An
    image lies on top when two of its sites clash, or when bonding it would
    make a narrow angle no molecule has.
    """
    groups: dict[tuple[str, str], list[int]] = {}
    for index, atom in enumerate(atoms):
        entry = atom.get(RECORD_KEY)
        if entry and entry["provenance"] == "cif_part":
            groups.setdefault((entry["assembly"], entry["alternative"]), []).append(index)
    for (_assembly, name), members in groups.items():
        images = [atoms[i].get("_symop_index", 0) or 0 for i in members]
        if len(set(images)) < 2:
            continue
        geometry = _Geometry(atoms, lattice, members)
        overlapping: dict[int, set[int]] = {image: set() for image in images}
        image_of = dict(zip(members, images))
        def overlap(a: int, b: int) -> None:
            if image_of[a] != image_of[b]:
                overlapping[image_of[a]].add(image_of[b])
                overlapping[image_of[b]].add(image_of[a])

        for i in members:
            for j, (_vector, distance) in geometry.near[i].items():
                if j in image_of and distance < _CLASH_FRACTION * (
                    geometry.radius[i] + geometry.radius[j]
                ):
                    overlap(i, j)
            if geometry.metal[i]:
                continue
            bonded = sorted(j for j in geometry.bonded[i] if j in image_of)
            for a, j in enumerate(bonded):
                for k in bonded[a + 1 :]:
                    if geometry._angle(i, j, k) < _MIN_ANGLE_DEG:
                        overlap(j, k)
                        overlap(i, j)
                        overlap(i, k)
        copy: dict[int, int] = {}
        for image in sorted(overlapping):
            taken = {copy[other] for other in overlapping[image] if other in copy}
            copy[image] = next(n for n in range(len(copy) + 1) if n not in taken)
        if len(set(copy.values())) < 2:
            continue
        for i in members:
            atoms[i][RECORD_KEY] = {
                "assembly": atoms[i][RECORD_KEY]["assembly"],
                "alternative": f"{name}@{copy[image_of[i]]}",
                "provenance": "symmetry",
            }


class _Geometry:
    """Periodic neighbours of the partial sites."""

    def __init__(self, atoms, lattice, pool) -> None:
        from molcrys_kit.analysis.interactions.bonding import get_bonding_threshold
        from molcrys_kit.constants import (
            get_atomic_radius,
            has_atomic_radius,
            is_metal_element,
        )
        from scipy.spatial import cKDTree

        self.atoms = atoms
        self.pool = pool
        self.elem = [str(atom.get("elem") or "") for atom in atoms]
        self.occ = [occupancy(atom) for atom in atoms]
        radius = {
            e: get_atomic_radius(e) if has_atomic_radius(e) else 0.5 for e in set(self.elem)
        }
        self.radius = [radius[e] for e in self.elem]
        self.metal = [bool(is_metal_element(e)) for e in self.elem]
        frac = np.asarray([atom["frac"] for atom in atoms], dtype=float)
        frac = frac - np.floor(frac)
        shifts = np.array(
            [(i, j, k) for i in (-1, 0, 1) for j in (-1, 0, 1) for k in (-1, 0, 1)]
        )
        images = (frac[None, :, :] + shifts[:, None, :]).reshape(-1, 3) @ lattice
        origin = np.tile(np.arange(len(atoms)), len(shifts))
        self._tree = cKDTree(images)
        self._images, self._origin, self._home = images, origin, frac @ lattice
        self._threshold = get_bonding_threshold
        #: atom -> {neighbour: (vector, distance)}, nearest image
        self.near: dict[int, dict[int, tuple[np.ndarray, float]]] = {}
        #: atom -> set of bonded neighbours
        self.bonded: dict[int, set[int]] = {}
        for i in pool:
            self._neighbours(i)
        self.clash: dict[int, set[int]] = {i: set() for i in pool}
        self.acute: list[tuple[int, int, int]] = []
        #: fully present centres whose partial neighbours exclude each other
        self.centres: set[int] = set()
        #: excluded or crowded pair -> repulsion on the centre's unit sphere
        self.crowding: dict[tuple[int, int], float] = {}
        self._find_exclusions()

    def _neighbours(self, i: int) -> None:
        if i in self.near:
            return
        table: dict[int, tuple[np.ndarray, float]] = {}
        for hit in self._tree.query_ball_point(self._home[i], 3.2):
            j = int(self._origin[hit])
            if j == i:
                continue
            vector = self._images[hit] - self._home[i]
            distance = float(np.linalg.norm(vector))
            if j not in table or distance < table[j][1]:
                table[j] = (vector, distance)
        self.near[i] = table
        self.bonded[i] = {
            j
            for j, (_v, d) in table.items()
            if d
            < self._threshold(
                self.radius[i], self.radius[j], self.metal[i], self.metal[j]
            )
        }

    def _angle(self, centre: int, i: int, j: int) -> float:
        """Angle i-centre-j, each end at its image nearest the centre."""
        self._neighbours(centre)
        u = self.near[centre][i][0]
        v = self.near[centre][j][0]
        norm = np.linalg.norm(u) * np.linalg.norm(v)
        if norm < 1e-9:
            return 0.0
        return float(np.degrees(np.arccos(np.clip(np.dot(u, v) / norm, -1.0, 1.0))))

    def _find_exclusions(self) -> None:
        members = set(self.pool)
        for i in self.pool:
            for j, (_vector, distance) in self.near[i].items():
                if j <= i or j not in members:
                    continue
                if self.occ[i] + self.occ[j] > 1.0 + _OCC_TOLERANCE:
                    continue
                if distance < _CLASH_FRACTION * (self.radius[i] + self.radius[j]):
                    self._exclude(i, j)
                    continue
                centres = [
                    k
                    for k in self.bonded[i] & self.bonded[j]
                    if not self.metal[k]
                ]
                if max(self.radius[i], self.radius[j]) < _LIGHT_RADIUS_A:
                    if centres:
                        # The centre they are closest to is the one that holds
                        # both; a farther one only looks bonded.
                        for k in centres:
                            self._neighbours(k)
                        k = min(centres, key=lambda k: self.near[k][i][1] + self.near[k][j][1])
                        if self._angle(k, i, j) < _MIN_ANGLE_LIGHT_DEG:
                            self._exclude(i, j)
                    elif distance < _LIGHT_CONTACT_A:
                        self._exclude(i, j)
                    continue
                for k in centres:
                    angle = self._angle(k, i, j)
                    if angle < _MIN_ANGLE_DEG and not self._ring_like(k, i, j, angle):
                        self.acute.append((i, j, k))
        self._exclude_around_centres()

    def _exclude_around_centres(self) -> None:
        """Rotational disorder: too many neighbours on a centre that is there.

        A non-metal centre that does not compete with two partial neighbours
        cannot hold both at an angle no single molecule has.
        """
        members = set(self.pool)
        around: dict[int, list[int]] = {}
        for i in self.pool:
            for k in self.bonded[i]:
                if not self.metal[k] and self.radius[k] >= _LIGHT_RADIUS_A:
                    if self.occ[k] + self.occ[i] > 1.0 + _OCC_TOLERANCE:
                        around.setdefault(k, []).append(i)
        for k, found in sorted(around.items()):
            pairs = [
                (i, j, self._angle(k, i, j))
                for a, i in enumerate(sorted(found))
                for j in sorted(found)[a + 1 :]
                if j in self.near[i]
                and self.occ[i] + self.occ[j] <= 1.0 + _OCC_TOLERANCE
            ]
            excluded = False
            for i, j, angle in pairs:
                if angle >= _MIN_ANGLE_CENTRE_DEG:
                    continue
                if self._ring_like(k, i, j, angle):
                    self.acute = [t for t in self.acute if t != (i, j, k)]
                    continue
                self._exclude(i, j)
                excluded = True
            if not excluded:
                continue
            self.centres.add(k)
            for i in found:
                for j in found:
                    if i < j and j in members and j in self.near[i]:
                        chord = 2.0 * np.sin(np.radians(self._angle(k, i, j)) / 2.0)
                        self.crowding[(i, j)] = 1.0 / max(float(chord), 0.05)
        self._centre_members = {k: around[k] for k in self.centres}

    def _ring_like(self, k: int, i: int, j: int, angle: float) -> bool:
        """``i``-``j``-``k`` reads as a three-membered ring of real bonds."""
        length = self.near[i][j][1] / (self.radius[i] + self.radius[j])
        low, high = _RING_BOND_RATIOS
        low_angle, high_angle = _RING_ANGLES_DEG
        if not (low_angle <= angle <= high_angle and low <= length <= high):
            return False
        if abs(self.occ[i] - self.occ[j]) > _OCC_TOLERANCE:
            return False
        self._neighbours(k)
        # A ring atom carries its own substituents; a rotor's sites do not.
        return any(
            n != k and n not in self.bonded[k] and n not in self.clash.get(m, ())
            for m in (i, j)
            for n in self.bonded[m]
        )

    def _exclude(self, i: int, j: int) -> None:
        self.clash[i].add(j)
        self.clash[j].add(i)

    def weight(self, i: int, j: int) -> float:
        """How much a bond argues for keeping two sites together."""
        ratio = self.near[i][j][1] / (self.radius[i] + self.radius[j])
        off = abs(ratio - 1.0)
        return 1.0 - 4.0 * max(0.0, off - _BOND_TOLERANCE) - _BOND_SLOPE * off

    def assemblies(self) -> list[list[int]]:
        """Partial sites linked by a clash, an equal-occupancy bond or a centre."""
        parent = {i: i for i in self.pool}

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        for i in self.pool:
            linked = set(self.clash[i])
            linked.update(
                j
                for j in self.bonded[i]
                if j in parent and abs(self.occ[i] - self.occ[j]) <= _OCC_TOLERANCE
            )
            for j in linked:
                parent[find(i)] = find(j)
        for found in self._centre_members.values():
            for i in found[1:]:
                parent[find(i)] = find(found[0])
        groups: dict[int, list[int]] = {}
        for i in self.pool:
            groups.setdefault(find(i), []).append(i)
        return [
            members
            for members in groups.values()
            if any(self.clash[i] for i in members)
        ]


def _assign(atoms, geometry, members, assembly, budget) -> int:
    """Split one assembly into alternatives and record them."""
    classes: list[list[int]] = []
    for i in sorted(members, key=lambda i: (-geometry.occ[i], i)):
        if classes and abs(geometry.occ[classes[-1][0]] - geometry.occ[i]) <= _OCC_TOLERANCE:
            classes[-1].append(i)
        else:
            classes.append([i])
    chosen: dict[int, str] = {}
    certain = True
    for rank, group in enumerate(classes):
        colours, clean = _partition(atoms, geometry, sorted(group), budget)
        certain &= clean
        for i, colour in colours.items():
            chosen[i] = f"{rank}.{colour}"
    certain &= _plausible(geometry, classes, chosen)
    for i in list(chosen):
        # A site on a symmetry element is shared by the images it touches.
        if int(atoms[i].get("_site_symmetry_order", 1) or 1) > 1 and not geometry.clash[i]:
            del chosen[i]
    images: dict[str, set] = {}
    for i, alternative in chosen.items():
        images.setdefault(alternative, set()).add(atoms[i].get("_symop_index"))
    sets = list(images.values())
    by_symmetry = len(sets) > 1 and not set.intersection(*sets)
    # Species sharing one position have nothing to group, so nothing to report.
    substitutional = all(
        geometry.near[i][j][1] < _SAME_PLACE_A
        for i in members
        for j in geometry.clash[i]
    )
    for i, alternative in chosen.items():
        atoms[i][RECORD_KEY] = {
            "assembly": assembly,
            "alternative": alternative,
            "provenance": "symmetry" if by_symmetry else "inferred",
        }
        if not substitutional:
            atoms[i][RECORD_KEY]["ambiguous"] = not certain
        atoms[i]["is_disordered"] = True
    return len(chosen)


def _plausible(geometry, classes, chosen) -> bool:
    """No stranded atom, and alternatives of one choice have one composition."""
    alternatives: dict[str, list[int]] = {}
    for i, name in chosen.items():
        alternatives.setdefault(name, []).append(i)
    for name, found in alternatives.items():
        if len(found) < 2:
            continue
        for i in found:
            if not any(chosen.get(j, name) == name for j in geometry.bonded[i]):
                return False

    def formula(name):
        return sorted(geometry.elem[i] for i in alternatives[name])

    for rank, group in enumerate(classes):
        same = [n for n in alternatives if n.split(".")[0] == str(rank)]
        if any(formula(n) != formula(same[0]) for n in same[1:]):
            return False
        for other in range(rank + 1, len(classes)):
            total = geometry.occ[group[0]] + geometry.occ[classes[other][0]]
            if abs(total - 1.0) <= _OCC_TOLERANCE:
                pair = [f"{rank}.0", f"{other}.0"]
                if all(n in alternatives for n in pair) and formula(pair[0]) != formula(pair[1]):
                    return False
    return True


def _partition(atoms, geometry, group, budget) -> tuple[dict[int, int], bool]:
    """Colour one equal-occupancy class with as few alternatives as possible.

    Returns the colouring and whether it was found without compromise.
    """
    inside = set(group)
    limit = max(1, int(1.0 / max(geometry.occ[group[0]], 1e-3) + 0.1))
    limit = min(limit, _MAX_ALTERNATIVES)
    fallback = None
    for k in range(1, limit + 1):
        found = _search(atoms, geometry, group, inside, k, budget)
        if found is None:
            continue
        colours, acute, complete = found
        if not acute:
            return colours, complete
        fallback = fallback or colours
    return fallback or _least_conflicting(geometry, group, inside, limit), False


def _least_conflicting(geometry, group, inside, k) -> dict[int, int]:
    """Deterministic last resort when no clash-free colouring was found."""
    colours: dict[int, int] = {}
    for i in _order(geometry, group, inside):
        colours[i] = min(
            range(k),
            key=lambda c: (sum(colours.get(j) == c for j in geometry.clash[i]), c),
        )
    return colours


def _order(geometry, group, inside) -> list[int]:
    """Breadth first over clashes and bonds, so constraints bind early."""
    seen: set[int] = set()
    out: list[int] = []
    for start in sorted(group, key=lambda i: (-len(geometry.clash[i]), i)):
        if start in seen:
            continue
        queue = [start]
        seen.add(start)
        for i in queue:
            out.append(i)
            for j in sorted(geometry.clash[i]) + sorted(geometry.bonded[i]):
                if j in inside and j not in seen:
                    seen.add(j)
                    queue.append(j)
    return out


def _search(atoms, geometry, group, inside, k, budget):
    """Best clash-free ``k``-colouring as ``(colours, acute count, certain)``.

    Ranked by: fewest narrow angles; bond weight kept minus the angular strain
    at every centre; most even element content; least crowding around shared
    centres; then the label suffix as a fixed tie-break. ``certain`` is false
    when the search ran out of budget or another picture scores nearly as well.
    """
    order = _order(geometry, group, inside)
    bonds = {
        i: {j: geometry.weight(i, j) for j in geometry.bonded[i] if j in inside}
        for i in group
    }
    acute = [
        (i, j, centre if centre in inside else None)
        for i, j, centre in geometry.acute
        if i in inside
        and j in inside
        # A partial centre from another occupancy class is not simultaneous.
        and (centre in inside or centre not in geometry.clash)
    ]
    acute_at: dict[int, list] = {}
    position = {atom: n for n, atom in enumerate(order)}
    for triple in acute:
        last = max((a for a in triple if a is not None), key=position.__getitem__)
        acute_at.setdefault(last, []).append(triple)
    # Upper bound on the bond weight still to be gained after each position.
    remaining = [0.0] * (len(order) + 1)
    for n in range(len(order) - 1, -1, -1):
        i = order[n]
        remaining[n] = remaining[n + 1] + sum(
            max(0.0, w) for j, w in bonds[i].items() if position[j] < n
        )

    def violations(colours, i) -> int:
        return sum(
            colours.get(a) == colours.get(b) and (c is None or colours.get(c) == colours[a])
            for a, b, c in acute_at.get(i, ())
        )

    def imbalance(colours) -> int:
        counts: dict[str, list[int]] = {}
        for i, colour in colours.items():
            counts.setdefault(geometry.elem[i], [0] * k)[colour] += 1
        return sum(max(row) - min(row) for row in counts.values())

    pairs = {p: w for p, w in geometry.crowding.items() if p[0] in inside and p[1] in inside}
    near_pairs: dict[int, list[tuple[int, float]]] = {}
    for (i, j), w in pairs.items():
        near_pairs.setdefault(i, []).append((j, w))
        near_pairs.setdefault(j, []).append((i, w))

    def added_crowding(colours, i) -> float:
        return sum(w for j, w in near_pairs.get(i, ()) if colours.get(j) == colours[i])

    def crowding(colours) -> float:
        return sum(w for (i, j), w in pairs.items() if colours[i] == colours[j])

    strain_at = strain_terms(geometry, inside, position, k)
    lengths = Lengths(geometry, inside, position)

    def picture(colours) -> frozenset:
        """The bonds this colouring draws: blind to renaming the colours."""
        return frozenset((i, j) for i in colours for j in bonds[i] if i < j and colours[i] == colours[j])

    def evaluate(colours):
        bad = 0
        gain = -sum(term(colours) for n in range(len(order)) for term in strain_at.get(n, ()))
        gain -= lengths.total(colours, len(order))
        for i in order:
            bad += violations(colours, i)
            gain += sum(
                w for j, w in bonds[i].items() if position[j] < position[i] and colours[j] == colours[i]
            )
        return (bad, -round(gain, 6), imbalance(colours), round(crowding(colours), 6))

    def clash_free(colours) -> bool:
        return all(
            colours[i] != colours[j]
            for i in colours
            for j in geometry.clash[i]
            if j in colours
        )

    # Seeds: symmetry image, then label suffix. They only win ties or give the
    # large-component search a start.
    seeds = []
    for key in ("_symop_index", "label"):
        tokens = {
            i: (str(atoms[i].get(key, ""))[-1:] if key == "label" else atoms[i].get(key))
            for i in order
        }
        names = sorted(set(tokens.values()), key=str)
        if len(names) == k:
            seed = {i: names.index(tokens[i]) for i in order}
            if clash_free(seed):
                seeds.append(seed)
    best = None
    for seed in seeds:
        score = evaluate(seed)
        if best is None or score < best[0]:
            best = (score, dict(seed))

    complete = True
    tied = False
    if len(order) <= _EXACT_LIMIT:
        allowed = max(0, min(_NODE_LIMIT, budget[0]))
        best, spent, tied = _exact(
            geometry, order, bonds, k, remaining,
            (violations, imbalance, added_crowding, strain_at, lengths, picture), best, allowed,
        )
        budget[0] -= spent
        complete = spent < allowed
    else:
        complete = False
    if not complete:
        greedy = _greedy(geometry, order, bonds, k)
        for start in seeds + ([greedy] if greedy else []):
            improved = _improve(geometry, order, k, dict(start), evaluate)
            if best is None or improved[0] < best[0]:
                best = improved
    if best is None:
        return None
    return best[1], best[0][0], complete and not tied


def _exact(geometry, order, bonds, k, remaining, measures, best, limit):
    """Branch and bound that never visits more than ``limit`` nodes.

    Returns the best colouring, the nodes spent, and whether a colouring that
    draws different bonds comes within ``_TIE_MARGIN`` of it.
    """
    violations, imbalance, added_crowding, strain_at, lengths, picture = measures
    colours: dict[int, int] = {}
    nodes = 0
    drawn = picture(best[1]) if best is not None else None
    # Score of the best credible colouring that draws something else.
    other: tuple | None = None

    def rivals(score) -> bool:
        return (
            score[0] == best[0][0]
            and score[2] <= best[0][2]
            and score[1] - best[0][1] < _TIE_MARGIN
        )

    def visit(n: int, used: int, bad: int, gain: float, crowd: float) -> None:
        nonlocal best, nodes, drawn, other
        if nodes >= limit:
            return
        nodes += 1
        if best is not None:
            tied = other is not None and rivals(other)
            # Until a rival is known, keep looking within the margin of the best.
            floor = (bad, -round(gain + remaining[n], 6))
            reach = (best[0][0], best[0][1] + (0.0 if tied else _TIE_MARGIN))
            if floor > reach:
                return
            # Crowding only grows; an even split cannot be improved on.
            if tied and floor == best[0][:2] and best[0][2] == 0 and crowd > best[0][3] + 1e-6:
                return
        if n == len(order):
            if used != k:
                return
            score = (bad, -round(gain, 6), imbalance(colours), round(crowd, 6))
            here = picture(colours)
            if best is None or score < best[0]:
                if best is not None and here != drawn:
                    other = best[0]
                best, drawn = (score, dict(colours)), here
            elif here != drawn and (other is None or not rivals(other) and rivals(score)):
                other = score
            return
        i = order[n]
        taken = {colours[j] for j in geometry.clash[i] if j in colours}
        options = []
        for colour in range(min(used + 1, k)):
            if colour in taken:
                continue
            extra = sum(w for j, w in bonds[i].items() if colours.get(j) == colour)
            colours[i] = colour
            extra -= sum(term(colours) for term in strain_at.get(n, ()))
            cost, undo = lengths.add(colours, n)
            lengths.undo(undo)
            extra -= cost
            options.append((-extra, added_crowding(colours, i), colour))
            del colours[i]
        for negative, added, colour in sorted(options):
            colours[i] = colour
            _cost, undo = lengths.add(colours, n)
            visit(
                n + 1, max(used, colour + 1), bad + violations(colours, i),
                gain - negative, crowd + added,
            )
            lengths.undo(undo)
            del colours[i]

    visit(0, 0, 0, 0.0, 0.0)
    return best, nodes, other is not None and rivals(other)


def _greedy(geometry, order, bonds, k):
    colours: dict[int, int] = {}
    for i in order:
        options = [
            c for c in range(k)
            if all(colours.get(j) != c for j in geometry.clash[i])
        ]
        if not options:
            return None
        colours[i] = max(
            options,
            key=lambda c: (sum(w for j, w in bonds[i].items() if colours.get(j) == c), -c),
        )
    return colours


def _improve(geometry, order, k, colours, evaluate):
    """Swap colours on connected clash chains while the score improves."""
    score = evaluate(colours)
    trials = 0
    for _pass in range(8):
        changed = False
        for i in order:
            for other in range(k):
                mine = colours[i]
                if other == mine or trials >= _TRIAL_LIMIT:
                    continue
                trials += 1
                chain = [i]
                seen = {i}
                for a in chain:
                    for b in geometry.clash[a]:
                        if b in colours and b not in seen and colours[b] in (mine, other):
                            seen.add(b)
                            chain.append(b)
                trial = dict(colours)
                for a in chain:
                    trial[a] = other if colours[a] == mine else mine
                trial_score = evaluate(trial)
                if trial_score < score:
                    colours, score, changed = trial, trial_score, True
        if not changed:
            break
    return score, colours
