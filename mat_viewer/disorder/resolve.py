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
_EXACT_LIMIT = 24
_NODE_LIMIT = 400_000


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
    count = 0
    for number, members in enumerate(geometry.assemblies()):
        count += _assign(atoms, geometry, members, f"site{number}")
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
        tree = cKDTree(images)
        home = frac @ lattice
        #: pool atom -> {neighbour: (vector, distance)}, nearest image
        self.near: dict[int, dict[int, tuple[np.ndarray, float]]] = {}
        #: pool atom -> set of bonded neighbours
        self.bonded: dict[int, set[int]] = {}
        for i in pool:
            table: dict[int, tuple[np.ndarray, float]] = {}
            for hit in tree.query_ball_point(home[i], 3.2):
                j = int(origin[hit])
                if j == i:
                    continue
                vector = images[hit] - home[i]
                distance = float(np.linalg.norm(vector))
                if j not in table or distance < table[j][1]:
                    table[j] = (vector, distance)
            self.near[i] = table
            self.bonded[i] = {
                j
                for j, (_v, d) in table.items()
                if d
                < get_bonding_threshold(
                    self.radius[i], self.radius[j], self.metal[i], self.metal[j]
                )
            }
        self.clash: dict[int, set[int]] = {i: set() for i in pool}
        self.acute: list[tuple[int, int, int]] = []
        self._find_exclusions()

    def _angle(self, centre: int, i: int, j: int) -> float:
        """Angle i-centre-j, from the pool atoms' own neighbour vectors."""
        u = -self.near[i][centre][0]
        v = u + self.near[i][j][0]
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
                        if any(self._angle(k, i, j) < _MIN_ANGLE_LIGHT_DEG for k in centres):
                            self._exclude(i, j)
                    elif distance < _LIGHT_CONTACT_A:
                        self._exclude(i, j)
                    continue
                for k in centres:
                    if self._angle(k, i, j) < _MIN_ANGLE_DEG:
                        self.acute.append((i, j, k))

    def _exclude(self, i: int, j: int) -> None:
        self.clash[i].add(j)
        self.clash[j].add(i)

    def weight(self, i: int, j: int) -> float:
        """How much a bond argues for keeping two sites together."""
        ratio = self.near[i][j][1] / (self.radius[i] + self.radius[j])
        return 1.0 - 4.0 * abs(ratio - 1.0)

    def assemblies(self) -> list[list[int]]:
        """Partial sites linked by a clash or an equal-occupancy bond."""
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
        groups: dict[int, list[int]] = {}
        for i in self.pool:
            groups.setdefault(find(i), []).append(i)
        return [
            members
            for members in groups.values()
            if any(self.clash[i] for i in members)
        ]


def _assign(atoms, geometry, members, assembly) -> int:
    """Split one assembly into alternatives and record them."""
    classes: list[list[int]] = []
    for i in sorted(members, key=lambda i: (-geometry.occ[i], i)):
        if classes and abs(geometry.occ[classes[-1][0]] - geometry.occ[i]) <= _OCC_TOLERANCE:
            classes[-1].append(i)
        else:
            classes.append([i])
    chosen: dict[int, str] = {}
    for rank, group in enumerate(classes):
        colours = _partition(atoms, geometry, sorted(group))
        for i, colour in colours.items():
            chosen[i] = f"{rank}.{colour}"
    for i in list(chosen):
        # A site on a symmetry element is shared by the images it touches.
        if int(atoms[i].get("_site_symmetry_order", 1) or 1) > 1 and not geometry.clash[i]:
            del chosen[i]
    images: dict[str, set] = {}
    for i, alternative in chosen.items():
        images.setdefault(alternative, set()).add(atoms[i].get("_symop_index"))
    sets = list(images.values())
    by_symmetry = len(sets) > 1 and not set.intersection(*sets)
    for i, alternative in chosen.items():
        atoms[i][RECORD_KEY] = {
            "assembly": assembly,
            "alternative": alternative,
            "provenance": "symmetry" if by_symmetry else "inferred",
        }
        atoms[i]["is_disordered"] = True
    return len(chosen)


def _partition(atoms, geometry, group) -> dict[int, int]:
    """Colour one equal-occupancy class with as few alternatives as possible."""
    inside = set(group)
    limit = max(1, int(1.0 / max(geometry.occ[group[0]], 1e-3) + 0.1))
    fallback = None
    for k in range(1, limit + 1):
        found = _search(atoms, geometry, group, inside, k)
        if found is None:
            continue
        colours, acute = found
        if not acute:
            return colours
        fallback = fallback or colours
    return fallback or {i: 0 for i in group}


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


def _search(atoms, geometry, group, inside, k):
    """Best clash-free ``k``-colouring as ``(colours, acute count)``.

    Ranked by: fewest narrow angles, most bond weight kept, most even element
    content, then the label suffix as a fixed tie-break.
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

    def evaluate(colours):
        bad = 0
        gain = 0.0
        for i in order:
            bad += violations(colours, i)
            gain += sum(
                w for j, w in bonds[i].items() if position[j] < position[i] and colours[j] == colours[i]
            )
        return (bad, -round(gain, 6), imbalance(colours))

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

    if len(order) <= _EXACT_LIMIT:
        best = _exact(geometry, order, bonds, k, remaining, violations, imbalance, best)
    else:
        greedy = _greedy(geometry, order, bonds, k)
        for start in seeds + ([greedy] if greedy else []):
            improved = _improve(geometry, order, k, dict(start), evaluate)
            if best is None or improved[0] < best[0]:
                best = improved
    if best is None:
        return None
    return best[1], best[0][0]


def _exact(geometry, order, bonds, k, remaining, violations, imbalance, best):
    colours: dict[int, int] = {}
    nodes = 0

    def visit(n: int, used: int, bad: int, gain: float) -> None:
        nonlocal best, nodes
        nodes += 1
        if nodes > _NODE_LIMIT and best is not None:
            return
        if best is not None:
            floor = (bad, -round(gain + remaining[n], 6))
            if floor > best[0][:2]:
                return
        if n == len(order):
            score = (bad, -round(gain, 6), imbalance(colours))
            if used == k and (best is None or score < best[0]):
                best = (score, dict(colours))
            return
        i = order[n]
        taken = {colours[j] for j in geometry.clash[i] if j in colours}
        options = []
        for colour in range(min(used + 1, k)):
            if colour in taken:
                continue
            extra = sum(w for j, w in bonds[i].items() if colours.get(j) == colour)
            options.append((-extra, colour))
        for negative, colour in sorted(options):
            colours[i] = colour
            visit(n + 1, max(used, colour + 1), bad + violations(colours, i), gain - negative)
            del colours[i]

    visit(0, 0, 0, 0.0)
    return best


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
    for _pass in range(8):
        changed = False
        for i in order:
            for other in range(k):
                mine = colours[i]
                if other == mine:
                    continue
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
