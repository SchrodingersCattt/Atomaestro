from __future__ import annotations

import copy
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .core import (
    MAX_ATOMS_AFTER_TRANSFORM,
    atoms_completing_fragment,
    atoms_completing_polyhedron,
    atoms_within_bonds,
    atoms_within_radius,
    rebuild_scene_with_atoms,
    replicate_atoms,
    resolve_seed_indices,
    slab_atoms_from_bundle,
)


__all__ = ["apply_one_transform", "apply_transforms", "transforms_cache_key"]

def _normalise_repeat_params(params: Dict[str, Any]) -> Tuple[int, int, int]:
    return (
        max(1, int(params.get("a", 1) or 1)),
        max(1, int(params.get("b", 1) or 1)),
        max(1, int(params.get("c", 1) or 1)),
    )


def _atoms_for_repeat(atoms: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Repeat the home cell, not the copies already drawn on its faces.

    Unit-cell display adds boundary replicas so a single cell looks closed.
    Replicating those copies stacks several atoms on one site. The bond
    lifter then drops every collided identity, which leaves floating atoms
    and a supercell whose bonds do not grow with the repeat counts.
    """
    from ..scene.drawing_identity import atom_is_visual_copy

    home = [atom for atom in atoms if not atom_is_visual_copy(atom)]
    return list(home) if home else list(atoms)


def _repeat_home_atoms(
    atoms: Sequence[Dict[str, Any]],
    M: np.ndarray,
) -> List[Dict[str, Any]]:
    """Keep finite molecular placements; repeat lattice sites from their wrapped home."""
    from molcrys_kit.utils.geometry import frac_to_cart

    from ..scene.drawing_identity import stamp_home_source
    from ..render.display_modes import _finite_molecule_indices, _molecule_index

    matrix = np.asarray(M, dtype=float)
    finite = _finite_molecule_indices(atoms)
    wrapped_atoms: List[Dict[str, Any]] = []
    for atom in atoms:
        if _molecule_index(atom) in finite and not atom.get("_strict_unit_cell"):
            wrapped_atoms.append(dict(atom))
            continue
        source_frac = atom.get("_wrapped_frac", atom.get("frac"))
        frac = np.asarray(source_frac, dtype=float)
        if frac.shape != (3,) or not np.all(np.isfinite(frac)):
            wrapped_atoms.append(dict(atom))
            continue
        folded = np.mod(frac, 1.0)
        folded[np.isclose(folded, 1.0, rtol=0.0, atol=1e-9)] = 0.0
        copied = dict(atom)
        copied["frac"] = folded
        copied["cart"] = frac_to_cart(folded, matrix)
        copied["_wrapped_frac"] = (
            float(folded[0]),
            float(folded[1]),
            float(folded[2]),
        )
        copied["_image_shift"] = (0, 0, 0)
        copied.pop("instance_kind", None)
        copied.pop("image_shift", None)
        copied.pop("source_site_id", None)
        # The fragment shortcut bonds co-moving unwrapped copies. Folding
        # each centre into the home cell breaks that rigid copy, so those
        # pairs would span the cell. Canonical image lookup still places
        # the bond on the neighbouring replica.
        copied.pop("_source_molecule_index", None)
        copied.pop("_cell_spanning_component", None)
        for flag in (
            "_is_boundary_replica",
            "_is_fragment_boundary_replica",
            "_is_bonded_image_replica",
            "_is_framework_context_replica",
            "_strict_unit_cell",
        ):
            copied.pop(flag, None)
        stamp_home_source(copied)
        wrapped_atoms.append(copied)
    return wrapped_atoms


def _closes_extended_copy(
    atom: Dict[str, Any], source_atoms: Sequence[Dict[str, Any]]
) -> bool:
    """A visual copy of an extended (rank >= 1) site in a non-strict cell.

    The rank is the drawn atom's ``_periodic_component_rank`` stamp, else
    the stamp scene assembly put on its canonical source atom.
    """
    from ..scene.drawing_identity import atom_is_visual_copy

    if not atom_is_visual_copy(atom) or atom.get("_strict_unit_cell"):
        return False
    if atom.get("_cell_spanning_component"):
        return True
    rank = atom.get("_periodic_component_rank")
    if rank is None:
        try:
            rank = source_atoms[int(atom["_source_index"])].get(
                "_periodic_component_rank"
            )
        except (KeyError, IndexError, TypeError, ValueError):
            rank = None
    try:
        return int(rank or 0) >= 1
    except (TypeError, ValueError):
        return False


def _closing_block_replicas(
    scene: Dict[str, Any],
    repeated: Sequence[Dict[str, Any]],
    M: np.ndarray,
    counts: Tuple[int, int, int],
    source_atoms: Optional[Sequence[Dict[str, Any]]],
) -> List[Dict[str, Any]]:
    """Close the outer faces of a repeated block like a single cell is closed.

    The repeated scene drew a set ``D0`` of ``(site, image)`` nodes: home
    sites plus the visual copies that close the cell (face, edge and corner
    images, or one-hop framework context). The closed block is the union of
    ``D0`` translated by every block offset. Home sites are already
    replicated by :func:`replicate_atoms`; this returns the translated
    visual copies of extended (rank >= 1) sites whose node is not drawn
    yet, so interior copies coincide with replicated home nodes and drop
    out, and only the block's outer faces, edges and corners gain sites.

    A strict cell (``unit_cell_boundary_replicas`` false or
    ``_strict_unit_cell`` copies) stays strict. Rank-0 copies keep the
    existing whole-fragment repeat (``_atoms_for_repeat`` drops them).
    """
    from ..scene.drawing_identity import (
        drawing_identity,
        indexed_source_site_id,
        stamp_drawing_identity,
    )
    from .core import _atom_copy, _contract_identity, _shift_cart

    if not source_atoms or not bool(scene.get("unit_cell_boundary_replicas", True)):
        return []
    copies = [
        atom
        for atom in scene.get("draw_atoms") or []
        if _closes_extended_copy(atom, source_atoms)
    ]
    if not copies:
        return []
    seen = set()
    for index, atom in enumerate(repeated):
        identity = _contract_identity(atom, source_atoms, index)
        if identity is not None:
            seen.add(identity)
    matrix = np.asarray(M, dtype=float)
    na, nb, nc = counts
    out: List[Dict[str, Any]] = []
    for ia in range(na):
        for ib in range(nb):
            for ic in range(nc):
                offset = (ia, ib, ic)
                offset_cart = _shift_cart(matrix, offset)
                for atom in copies:
                    moved = dict(atom)
                    moved["cart"] = np.asarray(atom["cart"], dtype=float) + offset_cart
                    frac = atom.get("frac")
                    if frac is None:
                        continue
                    moved["frac"] = np.asarray(frac, dtype=float) + np.asarray(
                        offset, dtype=float
                    )
                    identity = _contract_identity(moved, source_atoms, len(out))
                    if identity is None or identity in seen:
                        continue
                    seen.add(identity)
                    image = identity[1]
                    closing = _atom_copy(
                        moved,
                        image_shift=image,
                        new_label_suffix=None if image != (0, 0, 0) else "",
                    )
                    closing["_origin_label"] = atom.get(
                        "_origin_label", atom.get("label")
                    )
                    stamp_drawing_identity(
                        closing,
                        source_site_id=indexed_source_site_id(closing),
                        image_shift=image,
                        instance_kind=drawing_identity(atom)[2],
                    )
                    out.append(closing)
    return out


def apply_one_transform(
    scene: Dict[str, Any],
    transform: Dict[str, Any],
    *,
    bundle: Any = None,
    style: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Dispatch one transform-spec dict onto ``scene`` and return a new scene."""
    if not transform.get("enabled", True):
        return scene
    kind = str(transform.get("kind") or "")
    params = transform.get("params") or {}
    seeds = params.get("seeds")
    atoms = scene.get("draw_atoms") or []
    M = np.asarray(scene.get("M"), dtype=float)
    contract_sources = scene.get("_canonical_source_atoms")
    contract_sites = scene.get("_canonical_site_records")
    contract_bonds = scene.get("_canonical_bond_records")

    if kind == "repeat":
        na, nb, nc = _normalise_repeat_params(params)
        if (na, nb, nc) == (1, 1, 1):
            return scene
        new_atoms = replicate_atoms(
            _repeat_home_atoms(_atoms_for_repeat(atoms), M),
            M,
            na=na,
            nb=nb,
            nc=nc,
        )
        new_atoms.extend(
            _closing_block_replicas(
                scene, new_atoms, M, (na, nb, nc), contract_sources
            )
        )
        return rebuild_scene_with_atoms(scene, new_atoms, style=style)

    if kind == "grow_radius":
        seed_indices = resolve_seed_indices(atoms, seeds)
        radius = float(params.get("radius", 0.0) or 0.0)
        extra = atoms_within_radius(
            atoms,
            M,
            seed_indices=seed_indices,
            radius=radius,
            include_seeds=False,
        )
        merged = _merge_atoms(atoms, extra, source_atoms=contract_sources)
        return rebuild_scene_with_atoms(scene, merged, style=style)

    if kind == "grow_bonds":
        seed_indices = resolve_seed_indices(atoms, seeds)
        hops = int(params.get("hops", 1) or 1)
        extra = atoms_within_bonds(
            atoms,
            M,
            seed_indices=seed_indices,
            hops=hops,
            source_atoms=contract_sources,
            site_records=contract_sites,
            bond_records=contract_bonds,
        )
        merged = _merge_atoms(atoms, extra, source_atoms=contract_sources)
        return rebuild_scene_with_atoms(scene, merged, style=style)

    if kind == "complete_fragment":
        seed_indices = resolve_seed_indices(atoms, seeds)
        max_hops = int(params.get("max_hops", 32) or 32)
        extra = atoms_completing_fragment(
            atoms,
            M,
            seed_indices=seed_indices,
            source_atoms=contract_sources,
            site_records=contract_sites,
            bond_records=contract_bonds,
            max_hops=max_hops,
        )
        merged = _merge_atoms(atoms, extra, source_atoms=contract_sources)
        return rebuild_scene_with_atoms(scene, merged, style=style)

    if kind == "complete_polyhedron":
        seed_indices = resolve_seed_indices(atoms, seeds)
        cutoff = float(params.get("cutoff", 4.0) or 4.0)
        extra = atoms_completing_polyhedron(
            atoms,
            M,
            seed_indices=seed_indices,
            cutoff=cutoff,
        )
        merged = _merge_atoms(atoms, extra, source_atoms=contract_sources)
        return rebuild_scene_with_atoms(scene, merged, style=style)

    if kind == "by_symmetry":
        raise NotImplementedError(
            "by_symmetry requires a MolCrysKit-transformed SiteRecord/BondRecord "
            "contract and is not available through the strict transform API."
        )

    if kind == "slab":
        if bundle is None:
            return scene
        slab_atoms, slab_M, slab_analysis = slab_atoms_from_bundle(
            bundle,
            miller=tuple(params.get("miller", (1, 0, 0))),
            layers=params.get("layers"),
            min_thickness=params.get("min_thickness"),
            vacuum=float(params.get("vacuum", 10.0) or 10.0),
        )
        # The slab replaces the home cell entirely; pass an Identity-ish
        # SimpleNamespace cell so unit-cell-box callers still get
        # finite numbers without crashing on missing attributes.
        slab_cell = SimpleNamespace(
            a=float(np.linalg.norm(slab_M[0])),
            b=float(np.linalg.norm(slab_M[1])),
            c=float(np.linalg.norm(slab_M[2])),
            alpha=90.0,
            beta=90.0,
            gamma=90.0,
            volume=abs(float(np.linalg.det(slab_M))),
        )
        slab_scene = rebuild_scene_with_atoms(
            scene,
            slab_atoms,
            style=style,
            cell_override=slab_cell,
            M_override=slab_M,
            canonical_source_atoms=slab_atoms,
            canonical_site_records=[
                {
                    "global_index": int(record.global_index),
                    "molecule_index": int(record.molecule_index),
                    "local_index": int(record.local_index),
                    "asym_index": record.asym_index,
                    "sym_op_index": record.sym_op_index,
                    "image_shift": [int(value) for value in record.image_shift],
                }
                for record in slab_analysis.site_records
            ],
            canonical_bond_records=slab_analysis.bond_records,
        )
        # MolCrysKit's topological slab keeps molecules whole, so a finite
        # molecule with an undrawn bonded partner is a projection error.
        from ..scene.boundary import resolve_scene_boundary
        from ..scene.periodic import note_incomplete_finite_bonds

        incomplete = resolve_scene_boundary(slab_scene).diagnostics.incomplete_finite_bonds
        slab_scene["_incomplete_finite_bond_count"] = len(incomplete)
        note_incomplete_finite_bonds(len(incomplete), where="slab")
        return slab_scene

    raise ValueError(f"unknown transform kind: {kind!r}")


def _merge_atoms(
    base_atoms: Sequence[Dict[str, Any]],
    extra_atoms: Sequence[Dict[str, Any]],
    *,
    source_atoms,
) -> List[Dict[str, Any]]:
    """Merge ``extra_atoms`` onto ``base_atoms`` keeping unique
    ``(_origin_label, _image_shift)`` keys. Base atoms always win on
    duplicates so labels stay stable across re-runs.
    """
    from .core import _contract_identity

    if source_atoms is None:
        raise ValueError("transform merge requires canonical SiteRecord sources")
    seen: Dict[Tuple[int, Tuple[int, int, int]], int] = {}
    merged = [dict(atom) for atom in base_atoms]
    for idx, atom in enumerate(merged):
        key = _contract_identity(atom, source_atoms, idx)
        if key is None:
            raise ValueError("transformed atom lacks a SiteRecord source/image identity")
        seen[key] = idx
    for extra_index, atom in enumerate(extra_atoms):
        key = _contract_identity(atom, source_atoms, extra_index)
        if key is None:
            raise ValueError("transformed atom lacks a SiteRecord source/image identity")
        if key in seen:
            continue
        merged.append(atom)
        seen[key] = len(merged) - 1
    return merged


def apply_transforms(
    base_scene: Dict[str, Any],
    transforms: Sequence[Dict[str, Any]],
    *,
    bundle: Any = None,
    style: Optional[Dict[str, Any]] = None,
    max_atoms: int = MAX_ATOMS_AFTER_TRANSFORM,
) -> Dict[str, Any]:
    """Compose ``transforms`` in list order on ``base_scene``.

    Returns the original scene unchanged when ``transforms`` is empty
    so the cache hit-rate of the no-transform path stays at 100%
    (most users never enable a transform).
    """
    if not transforms:
        return base_scene
    scene = base_scene
    lineage: List[Dict[str, Any]] = []
    for transform in transforms:
        if not transform.get("enabled", True):
            continue
        scene = apply_one_transform(scene, transform, bundle=bundle, style=style)
        lineage.append(
            {
                "id": transform.get("id"),
                "kind": transform.get("kind"),
                "params": copy.deepcopy(transform.get("params") or {}),
            }
        )
        if len(scene.get("draw_atoms") or []) > max_atoms:
            raise ValueError(
                f"transform pipeline produced {len(scene['draw_atoms'])} atoms, "
                f"exceeds MAX_ATOMS_AFTER_TRANSFORM={max_atoms}. "
                "Reduce supercell size, lower grow radius / hops, or remove an op."
            )
    if scene is not base_scene:
        scene = dict(scene)
        scene["_transform_lineage"] = lineage
    return scene


def transforms_cache_key(transforms: Sequence[Dict[str, Any]]) -> Tuple:
    """Deterministic cache key for the transform list. Used by the
    backend's per-bundle scene cache so toggling a transform's
    ``enabled`` flag is a hash-lookup instead of a rebuild.

    We hash on ``kind`` + ``enabled`` + sorted ``params`` keys. The
    ``id`` is intentionally NOT in the key -- a rename without
    geometry change should hit the cache.
    """
    if not transforms:
        return ("none",)
    parts: List[Tuple] = []
    for transform in transforms:
        params = transform.get("params") or {}
        flat_params = tuple(
            (str(k), _hashable(params[k])) for k in sorted(params.keys())
        )
        parts.append(
            (
                str(transform.get("kind") or ""),
                bool(transform.get("enabled", True)),
                flat_params,
            )
        )
    return tuple(parts)


def _hashable(value: Any) -> Any:
    if isinstance(value, dict):
        return tuple(sorted((str(k), _hashable(v)) for k, v in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(_hashable(v) for v in value)
    if isinstance(value, np.ndarray):
        return tuple(value.flatten().tolist())
    return value
