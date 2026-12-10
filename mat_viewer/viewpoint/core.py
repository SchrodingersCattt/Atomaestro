"""Core auto-view-direction logic.

Relocated from ``mat_viewer.legacy.publication_view`` to provide a
clean, non-legacy import path and configurable weight system.

The search result is cached by content: atom positions, labels, lattice,
cell, the *resolved* weights (so a later ``register_view_score_weights``
call changes the key), the group selector, and the size policy. The cache
is consulted before MolCrysKit analysis runs, so a hit costs no analysis.
Formula units above ``scale.DENSE_ATOM_LIMIT`` scored atoms take the
bounded pair-sparse path in :mod:`mat_viewer.viewpoint.scale`.
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Any, Dict, List, Mapping, Optional

import numpy as np

from ..math.rotation import axis_camera_basis, largest_face_camera_axis
from ..structure import molcrys_bridge
from ..structure.geometry import view_rotation
from ..style.disorder import is_major
from ..style.palette import cov_r
from . import scale as _scale
from .scale import (
    OCCLUSION_DEPTH_GAIN,
    OCCLUSION_OVERLAP_FACTOR,
    CONTACT_DEPTH_GAIN,
    CONTACT_OVERLAP_FACTOR,
    CROWDING_CROSS_FACTOR,
    CROWDING_SECONDARY_FACTOR,
    CROWDING_SECONDARY_WEIGHT,
    PAIR_WEIGHT_CROSS,
    PAIR_WEIGHT_OTHER,
    PAIR_WEIGHT_PRIMARY,
    PAIR_WEIGHT_SECONDARY,
    ROBUST_SEPARATION_PAIRS,
    aspect_ratio,
    combine_terms,
    depth_spread,
    elevation_penalty,
    plane_coverage,
)

# ── Score weight profiles ────────────────────────────────────────────────────

VIEW_SCORE_WEIGHTS: Dict[str, Dict[str, float]] = {
    "default": {
        "organic_plane": 1.05,
        "organic_depth": 0.85,
        "aspect": 0.20,
        "robust_sep": 0.40,
        "close_contact": 1.15,
        "occlusion": 1.70,
        "cluster_crowding": 1.35,
        "elev_pen": 1.25,
    },
    "MPEP": {
        "organic_plane": 0.90,
        "organic_depth": 1.10,
        "close_contact": 1.35,
        "occlusion": 2.10,
        "cluster_crowding": 1.55,
    },
    "HPEP": {
        "organic_plane": 0.90,
        "organic_depth": 1.15,
        "close_contact": 1.25,
        "occlusion": 1.95,
        "cluster_crowding": 1.90,
    },
}

_REGISTERED_WEIGHTS: Dict[str, Dict[str, float]] = {}


def register_view_score_weights(name: str, weights: Dict[str, float]) -> None:
    """Register (or override) a named weight profile.

    Parameters
    ----------
    name
        Profile name. If it collides with a built-in, the registered
        version takes precedence.
    weights
        Partial or full dict of scoring weights. Missing keys will be
        filled from the ``default`` profile at resolve time.
    """
    _REGISTERED_WEIGHTS[name] = dict(weights)


def list_view_score_weights() -> List[str]:
    """Return sorted list of all available profile names (built-in + registered)."""
    return sorted(set(VIEW_SCORE_WEIGHTS) | set(_REGISTERED_WEIGHTS))


def _resolve_view_score_weights(
    name: Optional[str],
    overrides: Optional[Dict[str, float]] = None,
) -> Dict[str, float]:
    """Resolve final scoring weights.

    Priority: *overrides* kwarg > registered profile > built-in profile > default.
    """
    weights = dict(VIEW_SCORE_WEIGHTS["default"])
    # Layer built-in profile
    if name and name in VIEW_SCORE_WEIGHTS:
        weights.update(VIEW_SCORE_WEIGHTS[name])
    # Layer registered profile (takes precedence over built-in)
    if name and name in _REGISTERED_WEIGHTS:
        weights.update(_REGISTERED_WEIGHTS[name])
    # Layer explicit caller overrides (highest priority)
    if overrides:
        weights.update(overrides)
    return weights


# ── Internal helpers ─────────────────────────────────────────────────────────


def _sphere_view_grid(n_elev: int = 25, n_azim: int = 48) -> List[np.ndarray]:
    vecs: List[np.ndarray] = []
    for ie in range(n_elev):
        elev = np.radians(-75.0 + ie * (150.0 / max(n_elev - 1, 1)))
        cos_e = np.cos(elev)
        sin_e = np.sin(elev)
        for ia in range(n_azim):
            azim = np.radians(ia * 360.0 / n_azim)
            vecs.append(
                np.array([cos_e * np.cos(azim), cos_e * np.sin(azim), sin_e])
            )
    return vecs


def _pick_up_vector(view_vec, candidates):
    v = np.array(view_vec, dtype=float)
    v /= np.linalg.norm(v)
    best = None
    best_norm = -1.0
    for cand in candidates:
        c = np.array(cand, dtype=float)
        c_norm = np.linalg.norm(c)
        if c_norm < 1e-8:
            continue
        c /= c_norm
        screen_up = c - np.dot(c, v) * v
        screen_norm = np.linalg.norm(screen_up)
        if screen_norm > best_norm:
            best = screen_up / screen_norm if screen_norm > 1e-8 else None
            best_norm = screen_norm
    if best is not None:
        return best
    fallback = np.array([0.0, 0.0, 1.0])
    if abs(np.dot(fallback, v)) > 0.95:
        fallback = np.array([0.0, 1.0, 0.0])
    return fallback


def _classify_clusters(atoms):
    clusters: dict[int, list[int]] = {}
    for index, atom in enumerate(atoms):
        molecule_index = atom.get(
            "_source_molecule_index",
            atom.get("_molecule_index"),
        )
        if molecule_index is None:
            raise molcrys_bridge.StructureContractError(
                "auto_view requires SiteRecord molecule indices on every atom."
            )
        clusters.setdefault(int(molecule_index), []).append(index)
    organic = []
    anion = []
    for idxs in clusters.values():
        elems = {atoms[i]["elem"] for i in idxs if atoms[i]["elem"] != "H"}
        if "Cl" in elems:
            anion.append(sorted(idxs))
        elif "C" in elems or "N" in elems:
            organic.append(sorted(idxs))
    return organic, anion


def _molecule_groups(atoms):
    """Element-free grouping: every MolCrysKit molecule is one primary group."""
    clusters: dict[int, list[int]] = {}
    for index, atom in enumerate(atoms):
        molecule_index = atom.get(
            "_source_molecule_index",
            atom.get("_molecule_index"),
        )
        if molecule_index is None:
            raise molcrys_bridge.StructureContractError(
                "auto_view requires SiteRecord molecule indices on every atom."
            )
        clusters.setdefault(int(molecule_index), []).append(index)
    return [sorted(clusters[key]) for key in sorted(clusters)], []


# A selector maps the scored atoms to ``(primary_groups, secondary_groups)``.
# ``legacy_elements`` keeps the grouping this scorer has always used.
# ``molecules`` reads only MolCrysKit molecule indices, never element symbols.
VIEW_GROUP_SELECTORS = MappingProxyType(
    {"legacy_elements": _classify_clusters, "molecules": _molecule_groups}
)
DEFAULT_VIEW_GROUP_SELECTOR = "legacy_elements"


def _resolve_group_selector(selector):
    """Return ``(name, function, cacheable)`` for a selector name or callable."""
    if selector is None:
        selector = DEFAULT_VIEW_GROUP_SELECTOR
    if callable(selector):
        return str(getattr(selector, "__name__", "custom")), selector, False
    name = str(selector)
    if name not in VIEW_GROUP_SELECTORS:
        raise ValueError(
            f"unknown view group selector {name!r}; pick one of "
            f"{sorted(VIEW_GROUP_SELECTORS)} or pass a callable"
        )
    return name, VIEW_GROUP_SELECTORS[name], True


def _build_pair_exclusions(n_atoms, bond_pairs):
    adjacency = [set() for _ in range(n_atoms)]
    excluded = set()
    for i, j in bond_pairs:
        if i > j:
            i, j = j, i
        excluded.add((i, j))
        adjacency[i].add(j)
        adjacency[j].add(i)
    for i in range(n_atoms):
        for mid in adjacency[i]:
            for j in adjacency[mid]:
                if j == i:
                    continue
                a, b = sorted((i, j))
                excluded.add((a, b))
    return excluded


def _cluster_shape_p80(pts, cluster_radii):
    """Return ``(centroid, radial_p80)`` for a cluster's screen-space extent."""
    centroid = pts.mean(axis=0)
    radial = np.sqrt(((pts - centroid) ** 2).sum(axis=1)) + cluster_radii
    n = radial.size
    if n == 0:
        return centroid, 0.0
    if n == 1:
        return centroid, float(radial[0])
    sorted_r = np.sort(radial)
    rank = 0.8 * (n - 1)
    lo = int(np.floor(rank))
    hi = int(np.ceil(rank))
    frac = rank - lo
    if lo == hi:
        return centroid, float(sorted_r[lo])
    return centroid, float(sorted_r[lo] * (1 - frac) + sorted_r[hi] * frac)


def _cluster_crowding_penalty(pts_2d, radii, org_clusters, anion_clusters):
    def cluster_shape(idxs):
        if not idxs:
            return None
        idx_arr = np.asarray(idxs, dtype=int)
        return _cluster_shape_p80(pts_2d[idx_arr], radii[idx_arr])

    penalty = 0.0
    org_shapes = [cluster_shape(idxs) for idxs in org_clusters if idxs]
    ani_shapes = [cluster_shape(idxs) for idxs in anion_clusters if idxs]
    org_shapes = [item for item in org_shapes if item is not None]
    ani_shapes = [item for item in ani_shapes if item is not None]

    for oc, orad in org_shapes:
        for ac, arad in ani_shapes:
            dist = np.linalg.norm(oc - ac)
            thresh = CROWDING_CROSS_FACTOR * (orad + arad)
            if dist < thresh:
                penalty += ((thresh - dist) / max(thresh, 1e-6)) ** 2
    for i in range(len(ani_shapes)):
        for j in range(i + 1, len(ani_shapes)):
            ci, ri = ani_shapes[i]
            cj, rj = ani_shapes[j]
            dist = np.linalg.norm(ci - cj)
            thresh = CROWDING_SECONDARY_FACTOR * (ri + rj)
            if dist < thresh:
                penalty += CROWDING_SECONDARY_WEIGHT * ((thresh - dist) / max(thresh, 1e-6)) ** 2
    return penalty


def _view_plane_basis(view_vec):
    v = np.array(view_vec, dtype=float)
    v /= np.linalg.norm(v)
    anchor = (
        np.array([0.0, 0.0, 1.0]) if abs(v[2]) < 0.9 else np.array([0.0, 1.0, 0.0])
    )
    ex = np.cross(anchor, v)
    ex /= np.linalg.norm(ex)
    ey = np.cross(v, ex)
    ey /= np.linalg.norm(ey)
    return ex, ey


def _perturb_view(view_vec, dx_deg, dy_deg):
    ex, ey = _view_plane_basis(view_vec)
    v = np.array(view_vec, dtype=float)
    v /= np.linalg.norm(v)
    candidate = v + np.tan(np.radians(dx_deg)) * ex + np.tan(np.radians(dy_deg)) * ey
    candidate /= np.linalg.norm(candidate)
    return candidate


def _build_pair_weight_matrix(n, org_pos, anion_pos):
    """Precompute per-pair occlusion-penalty weights as an (N, N) matrix."""
    is_org = np.zeros(n, dtype=bool)
    is_ani = np.zeros(n, dtype=bool)
    if org_pos:
        is_org[np.asarray(list(org_pos), dtype=int)] = True
    if anion_pos:
        is_ani[np.asarray(list(anion_pos), dtype=int)] = True
    i_org = is_org[:, None]
    j_org = is_org[None, :]
    i_ani = is_ani[:, None]
    j_ani = is_ani[None, :]
    both_org = i_org & j_org
    org_ani_cross = (i_org & j_ani) | (j_org & i_ani)
    both_ani = i_ani & j_ani
    return np.where(
        both_org,
        PAIR_WEIGHT_PRIMARY,
        np.where(
            org_ani_cross,
            PAIR_WEIGHT_CROSS,
            np.where(both_ani, PAIR_WEIGHT_SECONDARY, PAIR_WEIGHT_OTHER),
        ),
    )


def _build_excluded_mask(n, excluded_pairs):
    """Precompute symmetric (N, N) bool mask of bond-excluded pairs."""
    mask = np.zeros((n, n), dtype=bool)
    if excluded_pairs:
        idx = np.array(list(excluded_pairs), dtype=int)
        mask[idx[:, 0], idx[:, 1]] = True
        mask[idx[:, 1], idx[:, 0]] = True
    return mask


def _score_auto_view(
    coords,
    radii,
    org_pos,
    anion_pos,
    org_clusters,
    anion_clusters,
    excluded_pairs,
    weights,
    view_vec,
    pair_weight_matrix=None,
    excluded_mask=None,
    *,
    return_terms=False,
):
    """Dense ``N x N`` scorer. ``scale.score_sparse`` sums the same terms."""
    R = view_rotation(view_vec)
    sx = coords @ R[0]
    sy = coords @ R[1]
    sz = coords @ R[2]
    pts_2d = np.stack([sx, sy], axis=1)

    org_idx = np.array(org_pos, dtype=int)
    org_2d = pts_2d[org_idx]
    organic_plane = plane_coverage(org_2d)
    org_depth = depth_spread(sz[org_idx])
    asp = aspect_ratio(sx, sy)

    diffs = pts_2d[:, None, :] - pts_2d[None, :, :]
    dists = np.sqrt((diffs**2).sum(axis=2) + 1e-12)
    dz = np.abs(sz[:, None] - sz[None, :])
    thresh = OCCLUSION_OVERLAP_FACTOR * (radii[:, None] + radii[None, :])

    n = len(coords)
    if pair_weight_matrix is None:
        pair_weight_matrix = _build_pair_weight_matrix(n, org_pos, anion_pos)
    if excluded_mask is None:
        excluded_mask = _build_excluded_mask(n, excluded_pairs)

    upper = np.triu(np.ones((n, n), dtype=bool), k=1)
    overlap_mat = thresh - dists
    safe_thresh = np.maximum(thresh, 1e-6)
    active = upper & (~excluded_mask) & (overlap_mat > 0)
    if active.any():
        depth_scale = np.clip(1.0 - dz / safe_thresh, 0.0, 1.0)
        contrib = (
            pair_weight_matrix
            * ((overlap_mat / safe_thresh) ** 2)
            * (1.0 + OCCLUSION_DEPTH_GAIN * depth_scale)
        )
        occlusion = float(contrib[active].sum())
    else:
        occlusion = 0.0

    robust_sep = 0.0
    close_contact = 0.0
    if anion_pos:
        anion_idx = np.array(anion_pos, dtype=int)
        org_ani_diffs = org_2d[:, None, :] - pts_2d[anion_idx][None, :, :]
        org_ani_dists = np.sqrt((org_ani_diffs**2).sum(axis=2) + 1e-12)
        org_thresh = CONTACT_OVERLAP_FACTOR * (
            radii[org_idx][:, None] + radii[anion_idx][None, :]
        )
        flat_dists = np.sort(org_ani_dists, axis=None)
        robust_sep = float(
            np.mean(flat_dists[: min(ROBUST_SEPARATION_PAIRS, len(flat_dists))])
        )
        overlap_oa = np.clip(org_thresh - org_ani_dists, 0.0, None)
        depth_scale = np.clip(
            1.0
            - np.abs(sz[org_idx][:, None] - sz[anion_idx][None, :])
            / np.maximum(org_thresh, 1e-6),
            0.0,
            1.0,
        )
        close_contact = float(
            np.sum(
                (overlap_oa / np.maximum(org_thresh, 1e-6))
                * (1.0 + CONTACT_DEPTH_GAIN * depth_scale)
            )
        )

    cluster_crowding = _cluster_crowding_penalty(
        pts_2d, radii, org_clusters, anion_clusters
    )

    terms = {
        "organic_plane": organic_plane,
        "organic_depth": org_depth,
        "aspect": float(asp),
        "robust_sep": robust_sep,
        "close_contact": close_contact,
        "occlusion": occlusion,
        "cluster_crowding": float(cluster_crowding),
        "elev_pen": float(elevation_penalty(view_vec)),
    }
    score = combine_terms(terms, weights)
    return (score, terms) if return_terms else score


# ── Search result and cache ──────────────────────────────────────────────────

_FEW_ATOM_VIEW = (0.174, 0.985, 0.000)
_FEW_ATOM_UP = (0.0, 0.0, 1.0)
_RANKED_CANDIDATES_REPORTED = 5


def _frozen(mapping) -> Mapping[str, Any]:
    return MappingProxyType(dict(mapping or {}))


@dataclass(frozen=True, eq=False)
class ViewSearch:
    """One occlusion search: the chosen direction plus its diagnostics."""

    direction: tuple[float, float, float]
    up: tuple[float, float, float]
    scale_policy: str
    selector: str
    weights: Mapping[str, float]
    scored_atom_count: int
    exclusions: Mapping[str, int]
    score: float | None = None
    terms: Mapping[str, float] = field(default_factory=dict)
    candidates: tuple[Mapping[str, Any], ...] = ()
    candidates_scored: int = 0
    reference: Mapping[str, Any] | None = None
    warnings: tuple[str, ...] = ()
    cached: bool = False


_AUTO_VIEW_CACHE: "OrderedDict[tuple, ViewSearch]" = OrderedDict()
_AUTO_VIEW_CACHE_MAX = 64
_AUTO_VIEW_CACHE_LOCK = threading.Lock()


def _cache_get(key) -> ViewSearch | None:
    with _AUTO_VIEW_CACHE_LOCK:
        hit = _AUTO_VIEW_CACHE.get(key)
        if hit is not None:
            _AUTO_VIEW_CACHE.move_to_end(key)
        return hit


def _cache_put(key, value: ViewSearch) -> None:
    with _AUTO_VIEW_CACHE_LOCK:
        _AUTO_VIEW_CACHE[key] = value
        _AUTO_VIEW_CACHE.move_to_end(key)
        while len(_AUTO_VIEW_CACHE) > _AUTO_VIEW_CACHE_MAX:
            _AUTO_VIEW_CACHE.popitem(last=False)


def clear_view_cache() -> None:
    """Drop every cached search result."""
    with _AUTO_VIEW_CACHE_LOCK:
        _AUTO_VIEW_CACHE.clear()


def _auto_view_cache_key(atoms, M, cell, weights, selector_name) -> tuple:
    """Content key. ``weights`` are the resolved weights, not the overrides,
    so updating a registered profile changes the key."""
    M_arr = np.asarray(M, dtype=float)
    pos_bytes = np.round(
        np.array([atom["cart"] for atom in atoms], dtype=float), 4
    ).tobytes()
    labels = tuple(str(atom.get("label") or atom.get("elem")) for atom in atoms)
    elems = tuple(str(atom.get("elem")) for atom in atoms)
    cell_key = None
    if cell is not None:
        try:
            cell_key = (
                round(float(cell.a), 5),
                round(float(cell.b), 5),
                round(float(cell.c), 5),
                round(float(cell.alpha), 4),
                round(float(cell.beta), 4),
                round(float(cell.gamma), 4),
            )
        except AttributeError:
            cell_key = tuple(
                np.round(np.asarray(cell, dtype=float), 5).flatten().tolist()
            )
    weights_key = tuple(
        sorted((str(key), float(value)) for key, value in (weights or {}).items())
    )
    return (
        _scale.policy_key(),
        len(atoms),
        pos_bytes,
        labels,
        elems,
        np.round(M_arr, 5).tobytes(),
        cell_key,
        weights_key,
        str(selector_name),
    )


def _pca_axes(centered: np.ndarray) -> list[np.ndarray]:
    """Three axes from a centered coordinate matrix.

    ``svd(..., full_matrices=False)`` returns one row per available
    component. A single point has one row and a two-point set has two, so
    indexing a third row raises ``IndexError``. Missing rows are filled
    with the coordinate axes. A fallback axis parallel to a vector already
    kept is skipped, so a rank-deficient line does not contribute the same
    direction twice. A failed or non-finite decomposition uses the
    coordinate axes alone.
    """
    fallback = [
        np.array([1.0, 0.0, 0.0]),
        np.array([0.0, 1.0, 0.0]),
        np.array([0.0, 0.0, 1.0]),
    ]
    points = np.asarray(centered, dtype=float)
    axes: list[np.ndarray] = []

    def _parallel(left: np.ndarray, right: np.ndarray) -> bool:
        left_norm = float(np.linalg.norm(left))
        right_norm = float(np.linalg.norm(right))
        if left_norm < 1e-8 or right_norm < 1e-8:
            return True
        cosine = abs(float(np.dot(left, right))) / (left_norm * right_norm)
        return cosine >= 1.0 - 1e-6

    if (
        points.ndim == 2
        and points.shape[1] == 3
        and points.shape[0] >= 1
        and np.all(np.isfinite(points))
    ):
        try:
            _u, _s, vt = np.linalg.svd(points, full_matrices=False)
        except np.linalg.LinAlgError:
            vt = None
        if getattr(vt, "ndim", 0) == 2:
            for row in vt:
                vector = np.asarray(row, dtype=float).reshape(-1)
                if (
                    vector.shape == (3,)
                    and np.all(np.isfinite(vector))
                    and float(np.linalg.norm(vector)) >= 1e-8
                    and not any(_parallel(vector, existing) for existing in axes)
                ):
                    axes.append(vector)
    for axis in fallback:
        if len(axes) >= 3:
            break
        if any(_parallel(axis, existing) for existing in axes):
            continue
        axes.append(axis.copy())
    return axes[:3]


# ── Public entry point ───────────────────────────────────────────────────────


def auto_view_dir(
    atoms,
    M,
    cell,
    compound_name: Optional[str] = None,
    weights: Optional[Dict[str, float]] = None,
    molcrys_analysis=None,
    *,
    selector=None,
):
    """Pick the best viewing direction for a crystal structure.

    Parameters
    ----------
    atoms
        Sequence of atom dicts with at least ``cart``, ``elem``, and ``label``.
    M
        Fractional-to-Cartesian row-lattice matrix (3×3).
    cell
        Unit cell object (attributes a, b, c, alpha, beta, gamma) or 3×3
        array.
    compound_name
        Optional name for looking up a pre-registered weight profile.
    weights
        Optional dict of scoring-weight overrides. Keys are any subset of:
        ``organic_plane``, ``organic_depth``, ``aspect``, ``robust_sep``,
        ``close_contact``, ``occlusion``, ``cluster_crowding``, ``elev_pen``.
        Supplied values override both the default and the compound profile.

    Returns
    -------
    tuple[ndarray, ndarray]
        ``(view_direction, up_vector)`` — unit vectors.

    A scored coordinate set with fewer than three singular vectors, including
    a single point, does not raise. The available vectors are kept and the
    missing axes are the coordinate axes, so candidate scoring still runs.
    Fewer than three non-hydrogen major atoms keep the fixed fallback
    direction. Non-finite coordinates use that same axis fallback instead of
    a partial vector.

    ``selector`` names a group selector from ``VIEW_GROUP_SELECTORS`` or is
    a callable. :func:`search_view_direction` returns the same direction
    with the score, term breakdown, ranked candidates and size policy.
    """
    result = search_view_direction(
        atoms,
        M,
        cell,
        compound_name=compound_name,
        weights=weights,
        molcrys_analysis=molcrys_analysis,
        selector=selector,
    )
    return np.array(result.direction, dtype=float), np.array(result.up, dtype=float)


def search_view_direction(
    atoms,
    M,
    cell,
    *,
    compound_name: Optional[str] = None,
    weights: Optional[Dict[str, float]] = None,
    molcrys_analysis=None,
    selector=None,
) -> ViewSearch:
    """Run (or reuse) one occlusion search and return its diagnostics.

    The cache is checked before MolCrysKit analysis. A supplied analysis is
    still validated first, because that check is cheap and a broken
    analysis must not be masked by an earlier hit.
    """
    selector_name, group_fn, cacheable = _resolve_group_selector(selector)
    resolved_weights = _resolve_view_score_weights(compound_name, overrides=weights)
    if molcrys_analysis is not None:
        molcrys_bridge.require_structure_contract(
            molcrys_analysis,
            atom_count=len(atoms),
            require_formula_unit=True,
        )
    cache_key = (
        _auto_view_cache_key(atoms, M, cell, resolved_weights, selector_name)
        if cacheable
        else None
    )
    if cache_key is not None:
        cached = _cache_get(cache_key)
        if cached is not None:
            return replace(cached, cached=True)

    source_atoms = [dict(atom) for atom in atoms]
    if molcrys_analysis is None:
        molcrys_analysis = molcrys_bridge.analyze(source_atoms, M)
        molcrys_bridge.require_structure_contract(
            molcrys_analysis,
            atom_count=len(source_atoms),
            require_formula_unit=True,
        )
    source_atoms = molcrys_bridge.atoms_with_site_provenance(
        source_atoms,
        molcrys_analysis,
    )
    sel_atoms = molcrys_bridge.select_formula_unit(
        source_atoms,
        M,
        analysis=molcrys_analysis,
    )
    result = _search(
        sel_atoms,
        M,
        molcrys_analysis,
        resolved_weights,
        selector_name,
        group_fn,
        source_count=len(source_atoms),
    )
    if cache_key is not None:
        _cache_put(cache_key, result)
    return result


def _largest_face_reference(M) -> dict[str, Any] | None:
    try:
        axis = largest_face_camera_axis(M)
        basis = axis_camera_basis(M, axis)
    except (ValueError, TypeError):
        return None
    return {"strategy": "largest_face", "axis": axis, "direction": basis[2], "up": basis[1]}


def _reference_payload(reference, chosen, score_fn) -> Mapping[str, Any] | None:
    """Record how the chosen direction differs from the largest-face view."""
    if reference is None:
        return None
    direction = np.asarray(reference["direction"], dtype=float)
    cosine = float(np.clip(np.dot(direction, np.asarray(chosen, dtype=float)), -1.0, 1.0))
    payload: dict[str, Any] = {
        "strategy": reference["strategy"],
        "axis": reference["axis"],
        "direction": [float(value) for value in direction],
        "up": [float(value) for value in reference["up"]],
        "angle_deg": float(np.degrees(np.arccos(cosine))),
    }
    if score_fn is not None:
        score, terms = score_fn(direction, return_terms=True)
        payload["score"] = float(score)
        payload["terms"] = _frozen(terms)
    return _frozen(payload)


def _candidate_search(score_fn, pca_axes, *, grid, refine_top, offsets):
    """Coarse grid plus local refinement; the historical search order."""
    candidates: List[np.ndarray] = []
    seen: set = set()

    def add_candidate(vec):
        v = np.array(vec, dtype=float)
        n = np.linalg.norm(v)
        if n < 1e-8:
            return
        v /= n
        key = tuple(np.round(v, 4))
        if key not in seen:
            seen.add(key)
            candidates.append(v)

    for axis in pca_axes:
        add_candidate(axis)
        add_candidate(-axis)
    for vec in _sphere_view_grid(n_elev=grid[0], n_azim=grid[1]):
        add_candidate(vec)

    ranked = [(score_fn(view_vec), view_vec) for view_vec in candidates]
    ranked.sort(key=lambda item: item[0], reverse=True)

    fine_candidates = []
    fine_seen: set = set()
    for _, base_vec in ranked[:refine_top]:
        for dx_deg in offsets:
            for dy_deg in offsets:
                cand = _perturb_view(base_vec, dx_deg, dy_deg)
                key = tuple(np.round(cand, 5))
                if key in fine_seen:
                    continue
                fine_seen.add(key)
                fine_candidates.append(cand)

    best_score = ranked[0][0]
    best_view = ranked[0][1]
    for view_vec in fine_candidates:
        score = score_fn(view_vec)
        if score > best_score:
            best_score = score
            best_view = view_vec
    return best_score, best_view, ranked, len(candidates) + len(fine_candidates)


def _search(sel_atoms, M, analysis, weights, selector_name, group_fn, *, source_count):
    warnings: list[str] = []
    hydrogens = sum(1 for at in sel_atoms if at["elem"] == "H")
    valid_atoms = [at for at in sel_atoms if at["elem"] != "H" and is_major(at)]
    exclusions = {
        "source_atoms": int(source_count),
        "outside_formula_unit": max(0, int(source_count) - len(sel_atoms)),
        "hydrogen": hydrogens,
        "minor_disorder": len(sel_atoms) - hydrogens - len(valid_atoms),
    }
    common = {
        "selector": selector_name,
        "weights": _frozen(weights),
        "scored_atom_count": len(valid_atoms),
    }
    reference = _largest_face_reference(M)
    if len(valid_atoms) < 3:
        warnings.append(
            "fewer than three non-hydrogen major atoms; kept the fixed fallback direction"
        )
        return ViewSearch(
            direction=_FEW_ATOM_VIEW,
            up=_FEW_ATOM_UP,
            scale_policy=_scale.POLICY_FEW_ATOMS,
            exclusions=_frozen(exclusions),
            reference=_reference_payload(reference, _FEW_ATOM_VIEW, None),
            warnings=tuple(warnings),
            **common,
        )

    kdtree = _scale.kdtree_class()
    policy = _scale.select_policy(len(valid_atoms), kdtree_available=kdtree is not None)
    if policy == _scale.POLICY_FALLBACK:
        warnings.append(
            f"scipy.spatial.cKDTree is unavailable and {len(valid_atoms)} scored atoms "
            f"exceed the dense limit of {_scale.DENSE_ATOM_LIMIT}; used the "
            "largest-face direction instead of the quadratic search"
        )
        if reference is None:
            direction, up = _FEW_ATOM_VIEW, _FEW_ATOM_UP
            warnings.append("the lattice is degenerate; kept the fixed fallback direction")
        else:
            direction = tuple(float(v) for v in reference["direction"])
            up = tuple(float(v) for v in reference["up"])
        return ViewSearch(
            direction=direction,
            up=up,
            scale_policy=policy,
            exclusions=_frozen(exclusions),
            reference=_reference_payload(reference, direction, None),
            warnings=tuple(warnings),
            **common,
        )

    scored_atoms = valid_atoms
    if policy == _scale.POLICY_SUBSAMPLED:
        keep = _scale.subsample_indices(len(valid_atoms))
        scored_atoms = [valid_atoms[int(index)] for index in keep]
        exclusions["subsampled_out"] = len(valid_atoms) - len(scored_atoms)
        stride = -(-len(valid_atoms) // max(len(scored_atoms), 1))
        warnings.append(
            f"scored {len(scored_atoms)} of {len(valid_atoms)} atoms (stride "
            f"{stride}) to bound the search"
        )
        common["scored_atom_count"] = len(scored_atoms)

    org_clusters, anion_clusters = group_fn(scored_atoms)
    if not org_clusters:
        org_clusters = [list(range(len(scored_atoms)))]
        warnings.append("no primary group was found; every scored atom forms one group")
    org_pos = sorted({idx for group in org_clusters for idx in group})
    anion_pos = sorted({idx for group in anion_clusters for idx in group})

    coords = np.array([at["cart"] for at in scored_atoms], dtype=float)
    radii = np.array([cov_r(at["elem"]) for at in scored_atoms], dtype=float)
    org_index = np.asarray(org_pos, dtype=int)
    if (
        org_index.size == 0
        or coords.ndim != 2
        or coords.shape[1] != 3
        or not np.all(np.isfinite(coords))
    ):
        centered = np.zeros((0, 3), dtype=float)
    else:
        org_coords = coords[org_index]
        centered = org_coords - org_coords.mean(axis=0)
    valid_by_source: dict[int, int] = {}
    for local_index, atom in enumerate(scored_atoms):
        source_index = atom.get("_source_index")
        if source_index is None:
            raise molcrys_bridge.StructureContractError(
                "auto_view requires SiteRecord global indices on selected atoms."
            )
        valid_by_source[int(source_index)] = local_index
    visible_bonds: list[tuple[int, int]] = []
    for record in analysis.bond_records:
        left = valid_by_source.get(int(record["left"]))
        right = valid_by_source.get(int(record["right"]))
        if left is not None and right is not None:
            visible_bonds.append((left, right))
    excluded_pairs = _build_pair_exclusions(len(scored_atoms), visible_bonds)
    exclusions["bonded_pairs"] = len(excluded_pairs)

    pca_axes = _pca_axes(centered)
    if policy == _scale.POLICY_DENSE:
        n_atoms_view = len(coords)
        pair_weight_matrix = _build_pair_weight_matrix(n_atoms_view, org_pos, anion_pos)
        excluded_mask = _build_excluded_mask(n_atoms_view, excluded_pairs)

        def score_fn(view_vec, return_terms=False):
            return _score_auto_view(
                coords,
                radii,
                org_pos,
                anion_pos,
                org_clusters,
                anion_clusters,
                excluded_pairs,
                weights,
                view_vec,
                pair_weight_matrix=pair_weight_matrix,
                excluded_mask=excluded_mask,
                return_terms=return_terms,
            )

    else:
        context = _scale.build_sparse_context(
            coords,
            radii,
            org_pos,
            anion_pos,
            org_clusters,
            anion_clusters,
            excluded_pairs,
            kdtree=kdtree,
        )

        def score_fn(view_vec, return_terms=False):
            return _scale.score_sparse(context, weights, view_vec, return_terms=return_terms)

    grid, refine_top, offsets = _scale.search_settings(policy)
    best_score, best_view, ranked, scored = _candidate_search(
        score_fn, pca_axes, grid=grid, refine_top=refine_top, offsets=offsets
    )
    up_vec = _pick_up_vector(
        best_view,
        pca_axes
        + [
            np.array([0.0, 0.0, 1.0]),
            np.array([0.0, 1.0, 0.0]),
            np.array([1.0, 0.0, 0.0]),
        ],
    )
    _, terms = score_fn(best_view, return_terms=True)
    direction = tuple(float(value) for value in best_view)
    return ViewSearch(
        direction=direction,
        up=tuple(float(value) for value in up_vec),
        scale_policy=policy,
        exclusions=_frozen(exclusions),
        score=float(best_score),
        terms=_frozen(terms),
        candidates=tuple(
            _frozen({"direction": [float(v) for v in vec], "score": float(score)})
            for score, vec in ranked[:_RANKED_CANDIDATES_REPORTED]
        ),
        candidates_scored=int(scored),
        reference=_reference_payload(reference, direction, score_fn),
        warnings=tuple(warnings),
        **common,
    )
