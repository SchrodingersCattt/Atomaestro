"""Display-mode atom selection helpers.

Moved from ``scene/core.py`` per the layered design: display-mode
filtering is part of the render pipeline (scene assembly), not
scene-state persistence.

See ``docs/agents/scene_api.md`` for the ``display_mode`` values.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from molcrys_kit.utils.geometry import frac_to_cart

from ..scene.drawing_identity import ensure_source_identity

# Snap values that ``np.mod`` leaves on the 1-boundary back onto 0 so a
# crystallographic site is not stored twice, once at each end of the axis.
_WRAP_ONE_ATOL = 1e-9


def _wrap_fractional(frac: Any) -> np.ndarray | None:
    """Fold one fractional coordinate into the home cell, with 1 identified as 0."""
    arr = np.asarray(frac, dtype=float)
    if arr.shape != (3,) or not np.all(np.isfinite(arr)):
        return None
    wrapped = np.mod(arr, 1.0)
    near_zero = np.isclose(wrapped, 0.0, rtol=0.0, atol=_WRAP_ONE_ATOL)
    near_one = np.isclose(wrapped, 1.0, rtol=0.0, atol=_WRAP_ONE_ATOL)
    if np.any(near_zero) or np.any(near_one):
        wrapped = np.array(wrapped, dtype=float, copy=True)
        wrapped[near_zero | near_one] = 0.0
    return wrapped


def _independent_wrapped_sites(
    atoms: list[dict[str, Any]],
    M: Any,
) -> list[dict[str, Any]]:
    """Return one wrapped crystallographic site per input atom.

    Ionic and inorganic lattices are not finite molecules. Keeping the
    MolCrysKit molecule index would union every member's face shift and
    translate the whole framework, and a non-zero periodic rank would
    suppress those face images in favour of a one-sided coordination
    shell. Each site is therefore replicated on its own.
    """
    M_arr = np.asarray(M, dtype=float)
    out: list[dict[str, Any]] = []
    for fallback_index, atom in enumerate(atoms):
        frac = _wrap_fractional(atom.get("frac"))
        if frac is None:
            continue
        copied = dict(atom)
        copied["frac"] = frac
        copied["cart"] = frac_to_cart(frac, M_arr)
        copied["_wrapped_frac"] = np.array(frac, dtype=float, copy=True)
        copied["_image_shift"] = (0, 0, 0)
        copied.setdefault("_source_index", fallback_index)
        for key in (
            "_source_molecule_index",
            "_periodic_component_rank",
            "_unwrapped",
            "_cell_spanning_component",
            "_is_boundary_replica",
            "_is_fragment_boundary_replica",
            "_is_framework_context_replica",
            "_is_bonded_image_replica",
            "instance_kind",
            "image_shift",
            "source_site_id",
        ):
            copied.pop(key, None)
        out.append(copied)
    return out


def _asymmetric_unit_atoms(atoms: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep one atom per crystallographic site, by symmetry provenance.

    Labels need not be unique, so they never decide. An atom without an
    ``_asym_index`` carries no symmetry and only its own copies merge. One
    site has one element, so provenance that gives an index to two elements
    (seen on hydrogens added by another tool) is not used at all.
    """
    elements: dict[Any, set] = {}
    for atom in atoms:
        elements.setdefault(atom.get("_asym_index"), set()).add(atom.get("elem"))
    elements.pop(None, None)
    trusted = all(len(found) == 1 for found in elements.values())
    selected: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    for position, atom in enumerate(atoms):
        if trusted and atom.get("_asym_index") is not None:
            key = ("asym", int(atom["_asym_index"]))
        else:
            key = ("source", int(atom.get("_source_index", position)))
        if key in seen:
            continue
        seen.add(key)
        selected.append(dict(atom))
    return selected


def _wrapped_unit_cell_atoms(
    atoms: list[dict[str, Any]],
    M: Any,
) -> list[dict[str, Any]]:
    """Return home-cell atom centres without periodic display replicas."""
    M_arr = np.asarray(M, dtype=float)
    out: list[dict[str, Any]] = []
    for source_index, atom in enumerate(atoms):
        source_frac = atom.get("_wrapped_frac", atom.get("frac"))
        wrapped = _wrap_fractional(source_frac)
        if wrapped is None:
            continue
        copied = dict(atom)
        copied["frac"] = wrapped
        copied["cart"] = frac_to_cart(wrapped, M_arr)
        copied["_wrapped_frac"] = wrapped.copy()
        copied["_image_shift"] = (0, 0, 0)
        copied["_strict_unit_cell"] = True
        copied.setdefault("_source_index", source_index)
        copied.pop("_is_boundary_replica", None)
        copied.pop("_is_fragment_boundary_replica", None)
        copied.pop("instance_kind", None)
        copied.pop("image_shift", None)
        copied.pop("source_site_id", None)
        out.append(copied)
    return out


# A finite molecule is a MolCrysKit fragment that can be drawn in one
# piece. One site is a crystallographic position, not a molecule. Rank
# above zero is a chain, layer, or framework.
_FINITE_MOLECULE_MIN_ATOMS = 2


def _molecule_index(atom: dict[str, Any]) -> int | None:
    """MolCrysKit molecule index, preferring the source-site stamp."""
    for key in ("_source_molecule_index", "_molecule_index"):
        value = atom.get(key)
        if value is None:
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return None


def _periodic_rank(atom: dict[str, Any]) -> int | None:
    """Periodic-component rank already stamped on ``atom``, if present."""
    if "_periodic_component_rank" not in atom:
        return None
    try:
        return int(atom["_periodic_component_rank"])
    except (TypeError, ValueError):
        return None


def _stamp_periodic_component_rank(
    chosen: list[dict[str, Any]],
    source_atoms: list[dict[str, Any]],
) -> None:
    """Copy periodic-component rank onto formula-unit atoms by source index.

    Formula-unit selection translates molecule images. The rank belongs
    to the source site, so a later split can tell a finite guest from
    the extended component without re-deriving the quotient graph.
    """
    ranks: dict[int, int] = {}
    for index, atom in enumerate(source_atoms):
        rank = _periodic_rank(atom)
        if rank is None:
            continue
        try:
            source = int(atom.get("_source_index", index))
        except (TypeError, ValueError):
            source = index
        ranks[source] = rank
    for index, atom in enumerate(chosen):
        try:
            source = int(atom.get("_source_index", index))
        except (TypeError, ValueError):
            continue
        rank = ranks.get(source)
        if rank is not None:
            atom["_periodic_component_rank"] = rank


def _finite_molecule_indices(atoms: list[dict[str, Any]]) -> set[int]:
    """Molecule indices that stay whole instead of being wrapped per site.

    A finite molecule has at least two atoms and periodic-component rank
    0 on every member. Missing ranks stay on the lattice path: an
    extended component must not be copied as one fragment.
    """
    counts: dict[int, int] = {}
    ranks: dict[int, int] = {}
    unranked: set[int] = set()
    for atom in atoms:
        key = _molecule_index(atom)
        if key is None:
            continue
        counts[key] = counts.get(key, 0) + 1
        rank = _periodic_rank(atom)
        if rank is None:
            unranked.add(key)
            continue
        ranks[key] = max(ranks.get(key, 0), rank)
    return {
        key
        for key, count in counts.items()
        if count >= _FINITE_MOLECULE_MIN_ATOMS
        and key not in unranked
        and ranks.get(key, 0) == 0
    }


def _finite_display_atom(
    continuous: dict[str, Any],
    source: dict[str, Any],
    molecule_index: int,
    fallback_index: int,
) -> dict[str, Any]:
    """Copy one unwrapped member and keep the identity the replica pass needs."""
    copied = dict(continuous)
    copied["_source_molecule_index"] = molecule_index
    rank = _periodic_rank(source)
    if rank is not None:
        copied["_periodic_component_rank"] = rank
    if "_source_index" not in copied:
        try:
            copied["_source_index"] = int(source.get("_source_index", fallback_index))
        except (TypeError, ValueError):
            copied["_source_index"] = fallback_index
    return copied


def _unit_cell_with_finite_molecules(
    atoms: list[dict[str, Any]],
    continuous_atoms: list[dict[str, Any]],
    M: Any,
) -> list[dict[str, Any]]:
    """Wrap the extended component and keep each finite molecule whole."""
    from .boundary_replicas import expand_boundary_replicas

    finite_ids = _finite_molecule_indices(atoms)
    parallel = len(continuous_atoms) == len(atoms)
    finite_atoms: list[dict[str, Any]] = []
    lattice_atoms: list[dict[str, Any]] = []
    for index, atom in enumerate(atoms):
        key = _molecule_index(atom)
        if key is not None and key in finite_ids:
            continuous = continuous_atoms[index] if parallel else atom
            finite_atoms.append(_finite_display_atom(continuous, atom, key, index))
        else:
            lattice_atoms.append(atom)
    chosen: list[dict[str, Any]] = []
    if finite_atoms:
        chosen.extend(expand_boundary_replicas(finite_atoms, M, ranked_components=True))
    if lattice_atoms:
        sites = _independent_wrapped_sites(lattice_atoms, M)
        chosen.extend(expand_boundary_replicas(sites, M))
    return chosen


def _formula_unit_with_finite_molecules(
    chosen: list[dict[str, Any]],
    source_atoms: list[dict[str, Any]],
    M: Any,
) -> list[dict[str, Any]]:
    """Keep finite formula-unit molecules and wrap the extended component."""
    _stamp_periodic_component_rank(chosen, source_atoms)
    finite_ids = _finite_molecule_indices(chosen)
    finite_flags: list[bool] = []
    rest: list[dict[str, Any]] = []
    for atom in chosen:
        key = _molecule_index(atom)
        is_finite = key is not None and key in finite_ids
        finite_flags.append(is_finite)
        if is_finite:
            atom["_source_molecule_index"] = key
        else:
            rest.append(atom)
    wrapped_rest = _independent_wrapped_sites(rest, M)
    finite = [atom for atom, flag in zip(chosen, finite_flags) if flag]
    if len(wrapped_rest) != len(rest):
        return finite + wrapped_rest
    wrapped = iter(wrapped_rest)
    return [
        atom if is_finite else next(wrapped)
        for atom, is_finite in zip(chosen, finite_flags)
    ]


def uses_continuous_atoms(
    display_mode: str,
    include_boundary_replicas: bool = True,
) -> bool:
    """Whether ``selected_atoms_for_mode`` reads the continuous molecule images.

    Unit-cell packing with boundary replicas and the asymmetric unit place
    whole molecules, so they need unwrapped coordinates. The strict wrap,
    ``cluster`` and ``formula_unit`` read other atom lists.
    """
    if display_mode == "unit_cell":
        return bool(include_boundary_replicas)
    return display_mode == "asymmetric_unit"


def selected_atoms_for_mode(
    ops: Any,
    atoms: list[dict[str, Any]],
    M: Any,
    cell: Any,
    display_mode: str = "formula_unit",
    formula_unit_atoms: list[dict[str, Any]] | None = None,
    unwrapped_atoms: list[dict[str, Any]] | None = None,
    include_boundary_replicas: bool = True,
    lattice_site_display: bool = False,
    ranked_components: bool = False,
) -> list[dict[str, Any]]:
    """Return the drawable atom list for the given display mode.

    ``display_mode`` is one of:

    - ``"formula_unit"`` — single formula unit (default)
    - ``"unit_cell"`` — conventional cell with boundary replicas
    - ``"asymmetric_unit"`` — only the asymmetric unit
    - ``"cluster"`` — every parsed atom, no PBC processing

    ``lattice_site_display`` is set for an extended connectivity regime
    (and, when that report is absent, for an inorganic composition).
    The extended component uses wrapped crystallographic sites. Unit-cell
    replicas of those sites are the symmetric 0/1 face, edge, and corner
    images. Formula-unit centres of that component are folded into the
    home cell instead of keeping a molecular unwrap that sits outside
    the box.

    A finite molecule in the same scene is exempt. It is a MolCrysKit
    molecule with at least two atoms and periodic-component rank 0.
    Those atoms keep the unwrap and whole-fragment replica path, so a
    molecule that crosses a face stays in one piece. Passing
    ``include_boundary_replicas=False`` is the explicit strict wrap:
    every site, including that molecule, is folded into the home cell.
    """
    from .boundary_replicas import expand_boundary_replicas

    continuous_atoms = unwrapped_atoms if unwrapped_atoms else atoms
    if display_mode == "unit_cell":
        if lattice_site_display and not include_boundary_replicas:
            # Explicit strict wrap. Face-crossing molecules are cut here.
            sites = _independent_wrapped_sites(atoms, M)
            for site in sites:
                site["_strict_unit_cell"] = True
            chosen = sites
        elif lattice_site_display:
            chosen = _unit_cell_with_finite_molecules(atoms, continuous_atoms, M)
        elif not include_boundary_replicas:
            chosen = _wrapped_unit_cell_atoms(atoms, M)
        else:
            base = [dict(atom) for atom in continuous_atoms]
            chosen = expand_boundary_replicas(base, M, ranked_components=ranked_components)
    elif display_mode == "asymmetric_unit":
        chosen = _asymmetric_unit_atoms(continuous_atoms)
    elif display_mode == "cluster":
        chosen = [dict(atom) for atom in atoms]
    else:
        # formula_unit: defer to MolCrysKit
        if formula_unit_atoms is not None:
            chosen = [dict(atom) for atom in formula_unit_atoms]
        else:
            from mat_viewer.structure import molcrys_bridge
            chosen = molcrys_bridge.select_formula_unit(atoms, M)
        if lattice_site_display:
            chosen = _formula_unit_with_finite_molecules(chosen, atoms, M)
    return ensure_source_identity(chosen)
