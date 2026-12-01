"""Project site-selected MCK internal degrees of freedom into crystal images."""

from __future__ import annotations

from typing import Annotated

import numpy as np
from pydantic import Field

from .path_records import RigidOptions, endpoint_map, export_path
from .paths import molecule_pairs


Pair = Annotated[list[str], Field(min_length=2, max_length=2)]


class ConformerOptions(RigidOptions):
    ring_sites: list[str] | None = Field(
        default=None, description="Ordered source site IDs around a simple ring."
    )
    torsion_bonds: list[Pair] | None = Field(
        default=None, description="Acyclic source bonds with a dihedral."
    )
    ring_bond_tolerance_A: float = Field(default=0.10, gt=0)


def conformer_path(inputs, options):
    from molcrys_kit.analysis.ring_conformation import (
        find_ring_systems,
        puckering_coordinates,
    )
    from molcrys_kit.operations import (
        best_atom_mapping,
        interpolate_molecule_with_internal_dofs,
        partition_at_bond,
    )
    from molcrys_kit.utils.lattice_mic import minimum_image_cartesian

    order, policy = endpoint_map(inputs, options)
    site = {s.site_id: s for s in inputs.snapshot.sites}

    def members(names):
        if not names or any(name not in site for name in names):
            raise ValueError("a ring or torsion must name source site IDs")
        chosen = [site[name] for name in names]
        if len({s.molecule_index for s in chosen}) != 1 or len(set(names)) != len(
            names
        ):
            raise ValueError(
                "a ring or torsion needs distinct sites in one source molecule"
            )
        return chosen[0].molecule_index, [s.local_index for s in chosen]

    selected_ring = (
        members(options.ring_sites) if options.ring_sites is not None else None
    )
    torsions = {}
    for pair in options.torsion_bonds or ():
        mol, edge = members(pair)
        torsions.setdefault(mol, []).append(edge)
    original = inputs.crystal.to_ase()
    frames = [original.copy() for _ in range(options.n_images)]
    reports = []
    for i, j, mapping in molecule_pairs(inputs, order):
        inputs.check_cancelled()
        a = inputs.crystal.molecules[i]
        b = inputs.target.molecules[j].copy()
        if not np.array_equal(best_atom_mapping(a, b), mapping):
            raise ValueError(
                "MolCrysKit's conformer correspondence differs from the requested atom map"
            )
        displacement = b.get_center_of_mass() - a.get_center_of_mass()
        shift = (
            minimum_image_cartesian(
                displacement, inputs.crystal.lattice, inputs.crystal.pbc
            )
            - displacement
        )
        b.translate(shift)
        systems = find_ring_systems(a)
        ring = None
        if selected_ring is not None and i == selected_ring[0]:
            ring = selected_ring[1]
            puckering_coordinates(a, ring)
        elif systems:
            if len(systems) != 1 or not systems[0].is_simple:
                raise ValueError(
                    "select a simple ring explicitly for multiple or non-simple ring systems"
                )
            ring = list(systems[0].ring_atoms)
        if ring is not None and not any(
            s.is_simple and set(s.ring_atoms) == set(ring) for s in systems
        ):
            raise ValueError(
                "internal-coordinate interpolation supports an MCK-classified simple ring"
            )
        bonds = torsions.get(i, []) if options.torsion_bonds is not None else None
        for left, right in bonds or ():
            partition = partition_at_bond(a, left, right)
            graph = a.get_graph()
            if (
                partition.is_ring_bond
                or min(graph.degree(left), graph.degree(right)) < 2
            ):
                raise ValueError(
                    "a requested torsion requires an acyclic bond with neighbors at both ends"
                )
        local_frames = interpolate_molecule_with_internal_dofs(
            a,
            b,
            n_images=options.n_images,
            rigid_method=options.method,
            ring_atoms=ring,
            torsion_bonds=bonds,
        )
        local_sites = sorted(
            (s for s in site.values() if s.molecule_index == i),
            key=lambda s: s.local_index,
        )
        indices = [s.global_index for s in local_sites]
        max_error = 0.0
        for k, local in enumerate(local_frames):
            frames[k].positions[indices] = local.positions
            if ring is not None:
                cycle = [*ring, ring[0]]

                def lengths(positions):
                    return np.linalg.norm(np.diff(positions[cycle], axis=0), axis=1)

                fraction = k / (len(local_frames) - 1)
                expected = (1.0 - fraction) * lengths(a.positions) + fraction * lengths(
                    b.positions[mapping]
                )
                error = float(np.max(np.abs(lengths(local.positions) - expected)))
                max_error = max(error, max_error)
                if error > options.ring_bond_tolerance_A:
                    raise ValueError(
                        f"ring edge deviation {error:.6g} Å in frame {k} exceeds the declared tolerance"
                    )
        reports.append(
            {
                "source_molecule": i,
                "target_molecule": j,
                "ring_sites": [local_sites[n].site_id for n in ring or ()],
                "max_ring_bond_deviation_A": max_error,
            }
        )
    return export_path(
        inputs,
        options,
        order,
        policy,
        options.method,
        frames,
        {
            "cell_mode": "fixed",
            "conformers": reports,
            "ring_bond_tolerance_A": options.ring_bond_tolerance_A,
        },
    )
