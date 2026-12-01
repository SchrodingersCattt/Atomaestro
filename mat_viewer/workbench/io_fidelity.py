"""Compare source evidence with what MolCrysKit reads back from a projection."""

from __future__ import annotations

from collections import Counter
import json
from typing import Literal

import numpy as np

from ..effects.snapshot import (
    _stored_or_live,
    canonical_metadata,
    properties_from_fingerprint,
    to_jsonable,
)
from .contracts import Parameters


class FieldFidelity(Parameters):
    field: str
    status: Literal["preserved", "changed", "lost", "absent", "unverified"]
    detail: str


def _field(name, present, same, *, encoded=True):
    if not present:
        return FieldFidelity(field=name, status="absent", detail="No source value.")
    if not encoded:
        return FieldFidelity(
            field=name,
            status="lost",
            detail="The projection has no field for this evidence.",
        )
    if same is None:
        return FieldFidelity(
            field=name,
            status="unverified",
            detail="Site correspondence is ambiguous after readback.",
        )
    if not same:
        return FieldFidelity(
            field=name, status="changed", detail="The readback differs from the source."
        )
    return FieldFidelity(
        field=name, status="preserved", detail="The readback matches the source."
    )


def _coords(crystal, sites, *, wrap):
    cart = np.asarray([s.cartesian_position_A for s in sites], dtype=float).reshape(
        -1, 3
    )
    if not wrap:
        return cart
    frac = cart @ np.linalg.inv(crystal.lattice)
    for axis, periodic in enumerate(crystal.pbc):
        if periodic:
            frac[:, axis] %= 1.0
            frac[frac[:, axis] >= 1, axis] = 0.0
    return frac


def _alignment(source, restored, sites, other, fmt):
    """Use written IDs, or unique equal-species positions for this writer's own round trip."""
    if len(sites) != len(other):
        return None, False
    same_metric = np.allclose(
        source.lattice @ source.lattice.T,
        restored.lattice @ restored.lattice.T,
        rtol=1e-6,
        atol=1e-6,
    )
    fraction = (
        same_metric
        and any(source.pbc)
        and tuple(source.pbc) == tuple(restored.pbc)
        and np.linalg.matrix_rank(source.lattice) == 3
        and np.linalg.matrix_rank(restored.lattice) == 3
    )
    left = _coords(source, sites, wrap=fraction)
    right = _coords(restored, other, wrap=fraction)
    tolerance = 2e-6 if fraction else 2e-5
    periodic = np.asarray(source.pbc) if fraction else np.zeros(3, dtype=bool)
    by_id = {s.site_id: i for i, s in enumerate(other)}
    if (
        fmt in {"native", "extxyz", "cif"}
        and len(by_id) == len(sites)
        and all(s.site_id in by_id for s in sites)
    ):
        order = [by_id[s.site_id] for s in sites]
        delta = left - right[order]
        delta[:, periodic] -= np.rint(delta[:, periodic])
        if np.all(np.abs(delta) <= tolerance) and all(
            s.symbol == other[j].symbol for s, j in zip(sites, order)
        ):
            return [other[j] for j in order], True

    # A writer may reissue an existing token to a different atom. Audit its
    # coordinates separately from identity; each equal-species match must
    # be unique in both directions. No chemical correspondence is inferred.
    from scipy.spatial import cKDTree

    aligned = [None] * len(sites)
    for symbol in sorted({s.symbol for s in sites}):
        a = [i for i, s in enumerate(sites) if s.symbol == symbol]
        b = [j for j, s in enumerate(other) if s.symbol == symbol]
        if len(a) != len(b):
            return None, False
        tree = cKDTree(right[b], boxsize=periodic.astype(float) if fraction else None)
        counts = tree.query_ball_point(left[a], tolerance, p=np.inf, return_length=True)
        if np.any(counts == 0):
            return None, False
        if np.any(counts > 1):
            return None, None
        _, indices = tree.query(left[a], p=np.inf)
        if len(set(indices)) != len(a):
            return None, None
        for i, j in zip(a, indices):
            aligned[i] = other[b[j]]
    return aligned, True


def _bond_signatures(crystal, mapped):
    bonds = []
    for record in crystal.get_bond_records():
        a = mapped[record.left_global_index]
        b = mapped[record.right_global_index]
        shift = tuple(int(value) for value in record.right_image_shift)
        if a > b:
            a, b, shift = b, a, tuple(-x for x in shift)
        bonds.append((a, b, shift, record.role, round(float(record.distance_A), 5)))
    return sorted(bonds)


def symmetry(crystal):
    metadata = crystal.metadata
    context = metadata.get("forward_context")
    return getattr(context, "symmetry", None) or metadata.get("crystal_symmetry")


def operation_set(crystal):
    group = symmetry(crystal)
    operations = getattr(group, "operations", ())
    return sorted(
        (
            tuple(np.rint(op.rotation).astype(int).ravel()),
            tuple(np.round(np.asarray(op.translation) % 1.0, 7)),
        )
        for op in operations
    )


_SITE_RECORD_ARRAYS = {
    "numbers",
    "positions",
    "label",
    "occupancy",
    "disorder_group",
    "assembly",
    "isotope",
    "formal_charge",
    "formal_charge_known",
    "u_cart",
    "uiso",
    "mck_atom_id",
    "image_shift",
    "frac_x",
    "frac_y",
    "frac_z",
    "asym_id",
    "sym_op_index",
    "site_symmetry_order",
    "molecule_index",
}


def _custom_array(crystal, sites, key):
    extra = getattr(crystal, "extra_arrays", {}).get(key)
    values = []
    for site in sites:
        local = crystal.molecules[site.molecule_index].arrays.get(key)
        if local is not None:
            values.append(local[site.local_index])
        else:
            values.append(extra[site.global_index] if extra is not None else None)
    return to_jsonable(values)


def _json_equal(left, right):
    return json.dumps(to_jsonable(left), sort_keys=True) == json.dumps(
        to_jsonable(right), sort_keys=True
    )


def fidelity(inputs, restored, fmt):
    source, snapshot = inputs.crystal, inputs.snapshot
    sites, other = source.get_site_records(), restored.get_site_records()
    aligned, geometric = _alignment(source, restored, sites, other, fmt)
    rich = fmt in {"native", "cif", "extxyz"}
    native = fmt == "native"
    rows = [
        _field(
            "elements",
            True,
            Counter(s.symbol for s in sites) == Counter(s.symbol for s in other),
        ),
        _field("positions", True, geometric),
        _field("periodic_flags", True, tuple(source.pbc) == tuple(restored.pbc)),
        _field(
            "cell_metric",
            bool(np.any(source.lattice)),
            np.allclose(
                source.lattice @ source.lattice.T,
                restored.lattice @ restored.lattice.T,
                rtol=1e-6,
                atol=1e-6,
            ),
            encoded=fmt != "xyz",
        ),
    ]

    def compare(attr, *, numeric=False):
        if aligned is None:
            return None
        for a, b in zip(sites, aligned):
            x, y = getattr(a, attr), getattr(b, attr)
            if x is None or y is None:
                if x is not y:
                    return False
            elif numeric:
                if not np.allclose(x, y, rtol=1e-6, atol=1e-6):
                    return False
            elif x != y:
                return False
        return True

    for name, attr, present, numeric in (
        ("site_ids", "site_id", bool(sites), False),
        ("labels", "label", any(s.label for s in sites), False),
        (
            "refined_occupancies",
            "occupancy",
            any(s.occupancy != 1.0 for s in sites),
            True,
        ),
        (
            "disorder_groups",
            "disorder_group",
            any(s.disorder_group for s in sites),
            False,
        ),
        (
            "disorder_assemblies",
            "disorder_assembly",
            any(s.disorder_assembly for s in sites),
            False,
        ),
        ("isotopes", "isotope", any(s.isotope is not None for s in sites), False),
        (
            "formal_charges_and_known_mask",
            "formal_charge",
            any(s.formal_charge is not None for s in sites),
            False,
        ),
        ("isotropic_adp", "uiso_A2", any(s.uiso_A2 is not None for s in sites), True),
        (
            "anisotropic_adp",
            "u_cart_A2",
            any(s.u_cart_A2 is not None for s in sites),
            True,
        ),
        (
            "asu_indices",
            "asym_index",
            any(s.asym_index is not None for s in sites),
            False,
        ),
        (
            "symmetry_indices",
            "sym_op_index",
            any(s.sym_op_index is not None for s in sites),
            False,
        ),
        (
            "site_image_shifts",
            "image_shift",
            any(any(s.image_shift) for s in sites),
            False,
        ),
    ):
        rows.append(_field(name, present, compare(attr, numeric=numeric), encoded=rich))
    indices = {s.global_index: i for i, s in enumerate(sites)}
    targets = {s.global_index: i for i, s in enumerate(aligned or [])}
    bonds = _bond_signatures(source, indices)
    rows.append(
        _field(
            "bonds_with_images_and_roles",
            bool(bonds),
            _bond_signatures(restored, targets) == bonds
            if aligned is not None
            else None,
            encoded=rich,
        )
    )

    def partition(items):
        groups = {}
        for i, item in enumerate(items):
            groups.setdefault(item.molecule_index, []).append(i)
        return sorted(tuple(group) for group in groups.values())

    rows.append(
        _field(
            "molecule_membership",
            bool(sites),
            partition(sites) == partition(aligned) if aligned is not None else None,
            encoded=rich,
        )
    )
    operations = operation_set(source)
    rows.append(
        _field(
            "source_symmetry_operations",
            bool(operations),
            operations == operation_set(restored),
            encoded=rich,
        )
    )
    chem = _stored_or_live(source, "chemistry")
    rows.append(
        _field(
            "chemistry_evidence",
            chem is not None,
            chem == _stored_or_live(restored, "chemistry"),
            encoded=rich,
        )
    )
    meta = canonical_metadata(source.metadata)
    rows.append(
        _field(
            "scientific_metadata",
            bool(meta),
            _json_equal(meta, restored.metadata),
            encoded=rich,
        )
    )
    extra = set(getattr(source, "extra_arrays", {}))
    for molecule in source.molecules:
        extra.update(molecule.arrays)
    for key in sorted(extra - _SITE_RECORD_ARRAYS):
        same = (
            None
            if aligned is None
            else _json_equal(
                _custom_array(source, sites, key), _custom_array(restored, aligned, key)
            )
        )
        rows.append(_field("site_array:" + key, True, same, encoded=rich))
    calc = getattr(source, "_calc_results", None)
    rows.append(
        _field(
            "calculator_results",
            bool(calc),
            _json_equal(calc, getattr(restored, "_calc_results", None)),
            encoded=fmt in {"native", "extxyz"},
        )
    )
    props = properties_from_fingerprint(snapshot.properties)
    rows.append(
        _field(
            "revision_properties",
            bool(props["site"] or props["structure"]),
            native,
            encoded=native,
        )
    )
    return rows
