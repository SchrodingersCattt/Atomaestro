"""Handedness monitors and hard-clash diagnostics for an exported path."""

from __future__ import annotations


def handedness_checks(source):
    """Monitor the signed geometry of mapped tetrahedral covalent neighborhoods."""
    from molcrys_kit.operations import SignedVolumeCoordinate

    adjacent = {}
    for edge in source.bonds:
        if edge.role == "covalent":
            i, j = edge.left_global_index, edge.right_global_index
            adjacent.setdefault(i, set()).add(j)
            adjacent.setdefault(j, set()).add(i)
    return [
        (center, SignedVolumeCoordinate(*sorted(neighbors)))
        for center, neighbors in adjacent.items()
        if len(neighbors) == 4
    ]


def collect_frame_diagnostics(inputs, source_ids, images, raw_frames, metadata, *, reactive=None):
    """Collect per-frame warnings and hard-clash records without writing files."""
    from molcrys_kit.analysis import check_hard_clash

    checked = handedness_checks(inputs.snapshot) if reactive is None else []
    signs = {}
    clashes = []
    warnings_by_frame = []
    clash_counts = []
    clash = None
    for i, raw in enumerate(raw_frames):
        inputs.check_cancelled()
        for center, coordinate in checked:
            volume, _ = coordinate.value_and_gradient(raw.positions, raw.cell, raw.pbc)
            if i == 0:
                signs[center] = np_sign(volume)
            elif signs[center] and volume * signs[center] <= 1.0e-8:
                raise ValueError(
                    f"mapped tetrahedral geometry at {source_ids[center]} changes handedness in frame {i}"
                )
        new_contacts = metadata[i].get("new_contacts", []) if metadata else []
        warnings = (
            [f"{len(new_contacts)} new geometric contacts"] if new_contacts else []
        )
        # MCK's atom-level hard-clash check uses coordinates, cell and PBC.
        clash = check_hard_clash(images[i])
        if not clash.passed:
            warnings.append(clash.message)
            clashes.append(
                {
                    "index": i,
                    "pairs": [
                        {
                            "source_site_ids": [source_ids[first], source_ids[second]],
                            "distance_A": distance,
                        }
                        for first, second, distance in clash.details["pairs"][:32]
                    ],
                    "clash_count": clash.details["clash_count"],
                }
            )
        warnings_by_frame.append(warnings)
        clash_counts.append(clash.details["clash_count"])
    return warnings_by_frame, clashes, clash_counts, clash


def np_sign(volume):
    import numpy as np

    return np.sign(volume) if abs(volume) > 1.0e-8 else 0
