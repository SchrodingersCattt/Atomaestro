"""Size policy and pair-sparse scoring for the occlusion viewpoint scorer.

The dense scorer in :mod:`mat_viewer.viewpoint.core` builds about ten
``N x N`` arrays for every candidate direction, so one search costs
``candidates x N^2`` time and ``N^2`` memory. That is the path every
formula unit up to :data:`DENSE_ATOM_LIMIT` scored atoms still takes, so
the directions chosen for ordinary catalog structures do not change.

Above that limit the search uses this module instead:

* Only atom pairs that can overlap in projection are visited. A 2-D
  ``cKDTree`` over the projected centres returns the pairs closer than the
  largest overlap threshold any pair can have, and every term is the same
  sum the dense scorer computes, evaluated on those pairs only.
* The candidate grid is coarser (:data:`SPARSE_GRID`) and only the best
  :data:`SPARSE_REFINE_TOP` coarse directions are refined.
* Above :data:`SPARSE_ATOM_CAP` scored atoms, a stride subsample keeps
  every k-th scored atom, in scored order, so at most the cap is scored.

Each choice depends only on the scored atom count, so the same input
always takes the same path and returns the same direction. The policy name
is reported as ``scale_policy`` in the recommendation diagnostics. Without
SciPy the search does not run the quadratic path on a large set: it uses
the largest-face direction and records why.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

import numpy as np

from ..structure.geometry import view_rotation

# Scoring constants shared by the dense scorer in ``core`` and the
# pair-sparse scorer below. ``tests/structure/test_viewpoint_scale.py``
# pins both scorers to the same score.
OCCLUSION_OVERLAP_FACTOR = 0.78
OCCLUSION_DEPTH_GAIN = 1.6
CONTACT_OVERLAP_FACTOR = 0.88
CONTACT_DEPTH_GAIN = 1.2
ROBUST_SEPARATION_PAIRS = 6
PAIR_WEIGHT_PRIMARY = 1.25
PAIR_WEIGHT_CROSS = 1.40
PAIR_WEIGHT_SECONDARY = 0.90
PAIR_WEIGHT_OTHER = 1.00
CROWDING_CROSS_FACTOR = 0.90
CROWDING_SECONDARY_FACTOR = 0.72
CROWDING_SECONDARY_WEIGHT = 0.55
ELEVATION_FREE_DEG = 55.0
ELEVATION_RAMP_DEG = 25.0
_DISTANCE_FLOOR_SQ = 1e-12
_THRESHOLD_FLOOR = 1e-6

# Size policy. Bump ``SCALE_POLICY_VERSION`` when a limit or grid changes
# so cached directions from the previous policy are not reused.
SCALE_POLICY_VERSION = 1
DENSE_ATOM_LIMIT = 256
SPARSE_ATOM_CAP = 1536
DENSE_GRID = (19, 36)
DENSE_REFINE_TOP = 8
DENSE_REFINE_OFFSETS_DEG = (-14, -8, -4, 0, 4, 8, 14)
SPARSE_GRID = (10, 18)
SPARSE_REFINE_TOP = 3
SPARSE_REFINE_OFFSETS_DEG = (-8, 0, 8)

POLICY_DENSE = "dense_pairs"
POLICY_SPARSE = "kdtree_pairs"
POLICY_SUBSAMPLED = "kdtree_pairs_subsampled"
POLICY_FALLBACK = "largest_face_fallback"
POLICY_FEW_ATOMS = "fixed_fallback"


def kdtree_class():
    """Return ``scipy.spatial.cKDTree``, or ``None`` when SciPy is missing."""
    try:
        from scipy.spatial import cKDTree
    except ImportError:
        return None
    return cKDTree


def policy_key() -> tuple:
    """Every setting that changes a search result, for the view cache key."""
    return (
        SCALE_POLICY_VERSION,
        int(DENSE_ATOM_LIMIT),
        int(SPARSE_ATOM_CAP),
        tuple(SPARSE_GRID),
        int(SPARSE_REFINE_TOP),
        tuple(SPARSE_REFINE_OFFSETS_DEG),
    )


def select_policy(n_atoms: int, *, kdtree_available: bool = True) -> str:
    """Name the search path for ``n_atoms`` scored atoms."""
    count = int(n_atoms)
    if count <= DENSE_ATOM_LIMIT:
        return POLICY_DENSE
    if not kdtree_available:
        return POLICY_FALLBACK
    if count <= SPARSE_ATOM_CAP:
        return POLICY_SPARSE
    return POLICY_SUBSAMPLED


def search_settings(policy: str) -> tuple[tuple[int, int], int, tuple]:
    """``(grid, refine_top, refine_offsets_deg)`` for a search policy."""
    if policy == POLICY_DENSE:
        return tuple(DENSE_GRID), int(DENSE_REFINE_TOP), tuple(DENSE_REFINE_OFFSETS_DEG)
    return tuple(SPARSE_GRID), int(SPARSE_REFINE_TOP), tuple(SPARSE_REFINE_OFFSETS_DEG)


def subsample_indices(n_atoms: int, cap: int | None = None) -> np.ndarray:
    """Every k-th index, with the smallest k that keeps at most ``cap``."""
    limit = SPARSE_ATOM_CAP if cap is None else int(cap)
    count = int(n_atoms)
    if limit <= 0:
        raise ValueError("subsample cap must be positive")
    if count <= limit:
        return np.arange(count, dtype=int)
    stride = -(-count // limit)
    return np.arange(0, count, stride, dtype=int)


# -- Terms shared with the dense scorer --------------------------------------


def plane_coverage(primary_2d: np.ndarray) -> float:
    """Geometric mean of the projected primary-group covariance axes."""
    center = primary_2d.mean(axis=0)
    cov = np.cov((primary_2d - center).T) if len(primary_2d) > 2 else np.eye(2) * 1e-4
    eigvals = np.clip(np.linalg.eigvalsh(cov), 1e-8, None)
    return float(np.sqrt(eigvals[0] * eigvals[1]))


def depth_spread(primary_depths: np.ndarray) -> float:
    """10th to 90th percentile depth range of the primary atoms."""
    ordered = np.sort(primary_depths)
    count = ordered.size
    if count < 2:
        return 0.0
    rank_lo = 0.10 * (count - 1)
    rank_hi = 0.90 * (count - 1)
    lo_lo = int(np.floor(rank_lo))
    lo_hi = int(np.ceil(rank_lo))
    hi_lo = int(np.floor(rank_hi))
    hi_hi = int(np.ceil(rank_hi))
    p10 = ordered[lo_lo] + (rank_lo - lo_lo) * (ordered[lo_hi] - ordered[lo_lo])
    p90 = ordered[hi_lo] + (rank_hi - hi_lo) * (ordered[hi_hi] - ordered[hi_lo])
    return float(p90 - p10)


def aspect_ratio(sx: np.ndarray, sy: np.ndarray):
    all_w = sx.max() - sx.min()
    all_h = sy.max() - sy.min()
    return min(all_w, all_h) / max(all_w, all_h) if max(all_w, all_h) > 1e-6 else 0.0


def elevation_penalty(view_vec) -> float:
    vector = np.array(view_vec, dtype=float)
    vector /= np.linalg.norm(vector)
    elev_deg = np.degrees(np.arcsin(np.clip(vector[2], -1, 1)))
    return max(0.0, (abs(elev_deg) - ELEVATION_FREE_DEG) / ELEVATION_RAMP_DEG)


def combine_terms(terms: Mapping[str, float], weights: Mapping[str, float]) -> float:
    """Weighted score, summed in the historical order."""
    return (
        terms["organic_plane"] * weights["organic_plane"]
        + terms["organic_depth"] * weights["organic_depth"]
        + terms["robust_sep"] * weights["robust_sep"]
        + terms["aspect"] * weights["aspect"]
        - terms["close_contact"] * weights["close_contact"]
        - terms["occlusion"] * weights["occlusion"]
        - terms["cluster_crowding"] * weights["cluster_crowding"]
        - terms["elev_pen"] * weights["elev_pen"]
    )


# -- Pair-sparse scorer -------------------------------------------------------


@dataclass(frozen=True, eq=False)
class SparseContext:
    """Per-search arrays for :func:`score_sparse`."""

    coords: np.ndarray
    radii: np.ndarray
    is_primary: np.ndarray
    is_secondary: np.ndarray
    primary_index: np.ndarray
    secondary_index: np.ndarray
    primary_groups: tuple
    secondary_groups: tuple
    excluded_codes: np.ndarray
    pair_radius: float
    kdtree: Any


def build_sparse_context(
    coords,
    radii,
    primary_pos: Sequence[int],
    secondary_pos: Sequence[int],
    primary_groups,
    secondary_groups,
    excluded_pairs,
    *,
    kdtree=None,
) -> SparseContext:
    tree_class = kdtree if kdtree is not None else kdtree_class()
    if tree_class is None:
        raise RuntimeError("the pair-sparse viewpoint scorer needs scipy.spatial.cKDTree")
    coords = np.asarray(coords, dtype=float)
    radii = np.asarray(radii, dtype=float)
    count = len(coords)
    primary_index = np.asarray(sorted(primary_pos), dtype=int)
    secondary_index = np.asarray(sorted(secondary_pos), dtype=int)
    is_primary = np.zeros(count, dtype=bool)
    is_secondary = np.zeros(count, dtype=bool)
    is_primary[primary_index] = True
    is_secondary[secondary_index] = True
    codes = sorted(
        {min(int(i), int(j)) * count + max(int(i), int(j)) for i, j in excluded_pairs}
    )
    largest = float(radii.max()) if count else 0.0
    pair_radius = max(OCCLUSION_OVERLAP_FACTOR, CONTACT_OVERLAP_FACTOR) * 2.0 * largest
    return SparseContext(
        coords=coords,
        radii=radii,
        is_primary=is_primary,
        is_secondary=is_secondary,
        primary_index=primary_index,
        secondary_index=secondary_index,
        primary_groups=tuple(tuple(int(i) for i in group) for group in primary_groups),
        secondary_groups=tuple(tuple(int(i) for i in group) for group in secondary_groups),
        excluded_codes=np.asarray(codes, dtype=np.int64),
        pair_radius=float(pair_radius),
        kdtree=tree_class,
    )


def _pair_weights(ctx: SparseContext, i: np.ndarray, j: np.ndarray) -> np.ndarray:
    pi, pj = ctx.is_primary[i], ctx.is_primary[j]
    si, sj = ctx.is_secondary[i], ctx.is_secondary[j]
    both_primary = pi & pj
    cross = (pi & sj) | (pj & si)
    both_secondary = si & sj
    return np.where(
        both_primary,
        PAIR_WEIGHT_PRIMARY,
        np.where(
            cross,
            PAIR_WEIGHT_CROSS,
            np.where(both_secondary, PAIR_WEIGHT_SECONDARY, PAIR_WEIGHT_OTHER),
        ),
    )


def _pair_distances(pts: np.ndarray, i: np.ndarray, j: np.ndarray) -> np.ndarray:
    diff = pts[i] - pts[j]
    return np.sqrt((diff**2).sum(axis=1) + _DISTANCE_FLOOR_SQ)


def _occlusion(ctx: SparseContext, pts, depth, pairs) -> float:
    if pairs.size == 0:
        return 0.0
    i = pairs[:, 0].astype(np.int64)
    j = pairs[:, 1].astype(np.int64)
    if ctx.excluded_codes.size:
        keep = ~np.isin(i * len(ctx.coords) + j, ctx.excluded_codes)
        i, j = i[keep], j[keep]
    thresh = OCCLUSION_OVERLAP_FACTOR * (ctx.radii[i] + ctx.radii[j])
    overlap = thresh - _pair_distances(pts, i, j)
    active = overlap > 0
    if not active.any():
        return 0.0
    i, j, thresh, overlap = i[active], j[active], thresh[active], overlap[active]
    safe = np.maximum(thresh, _THRESHOLD_FLOOR)
    depth_scale = np.clip(1.0 - np.abs(depth[i] - depth[j]) / safe, 0.0, 1.0)
    contrib = (
        _pair_weights(ctx, i, j)
        * ((overlap / safe) ** 2)
        * (1.0 + OCCLUSION_DEPTH_GAIN * depth_scale)
    )
    return float(contrib.sum())


def _contacts(ctx: SparseContext, pts, depth, pairs) -> tuple[float, float]:
    primary, secondary = ctx.primary_index, ctx.secondary_index
    if secondary.size == 0 or primary.size == 0:
        return 0.0, 0.0
    # Robust separation: mean of the smallest projected primary-secondary
    # distances. Each primary atom's nearest secondary atoms contain every
    # pair of that global set.
    nearest_count = min(ROBUST_SEPARATION_PAIRS, secondary.size)
    _, nearest = ctx.kdtree(pts[secondary]).query(pts[primary], k=nearest_count)
    nearest = np.asarray(nearest, dtype=int).reshape(primary.size, nearest_count)
    left = np.repeat(primary, nearest_count)
    right = secondary[nearest.reshape(-1)]
    candidates = np.sort(_pair_distances(pts, left, right))
    kept = min(ROBUST_SEPARATION_PAIRS, primary.size * secondary.size)
    robust_sep = float(np.mean(candidates[:kept]))

    close_contact = 0.0
    if pairs.size:
        i = pairs[:, 0].astype(np.int64)
        j = pairs[:, 1].astype(np.int64)
        multiplicity = (
            (ctx.is_primary[i] & ctx.is_secondary[j]).astype(float)
            + (ctx.is_primary[j] & ctx.is_secondary[i]).astype(float)
        )
        chosen = multiplicity > 0
        i, j, multiplicity = i[chosen], j[chosen], multiplicity[chosen]
        if i.size:
            thresh = np.maximum(
                CONTACT_OVERLAP_FACTOR * (ctx.radii[i] + ctx.radii[j]), _THRESHOLD_FLOOR
            )
            overlap = np.clip(
                CONTACT_OVERLAP_FACTOR * (ctx.radii[i] + ctx.radii[j])
                - _pair_distances(pts, i, j),
                0.0,
                None,
            )
            depth_scale = np.clip(1.0 - np.abs(depth[i] - depth[j]) / thresh, 0.0, 1.0)
            close_contact += float(
                np.sum(
                    multiplicity
                    * (overlap / thresh)
                    * (1.0 + CONTACT_DEPTH_GAIN * depth_scale)
                )
            )
    # An atom in both sets also pairs with itself at the distance floor.
    both = np.flatnonzero(ctx.is_primary & ctx.is_secondary)
    if both.size:
        raw = CONTACT_OVERLAP_FACTOR * (2.0 * ctx.radii[both])
        thresh = np.maximum(raw, _THRESHOLD_FLOOR)
        overlap = np.clip(raw - np.sqrt(_DISTANCE_FLOOR_SQ), 0.0, None)
        close_contact += float(np.sum((overlap / thresh) * (1.0 + CONTACT_DEPTH_GAIN)))
    return robust_sep, close_contact


def _group_shapes(pts, radii, groups) -> tuple[np.ndarray, np.ndarray]:
    """Centroid and 80th-percentile radial extent of every non-empty group."""
    members = [np.asarray(group, dtype=int) for group in groups if len(group)]
    if not members:
        return np.zeros((0, 2), dtype=float), np.zeros(0, dtype=float)
    lengths = np.asarray([member.size for member in members], dtype=int)
    flat = np.concatenate(members)
    group_id = np.repeat(np.arange(len(members)), lengths)
    member_pts = pts[flat]
    centroids = np.zeros((len(members), 2), dtype=float)
    np.add.at(centroids, group_id, member_pts)
    centroids /= lengths[:, None]
    radial = np.sqrt(((member_pts - centroids[group_id]) ** 2).sum(axis=1)) + radii[flat]
    ordered = radial[np.lexsort((radial, group_id))]
    starts = np.concatenate(([0], np.cumsum(lengths)[:-1]))
    rank = 0.8 * (lengths - 1)
    lo = np.floor(rank).astype(int)
    hi = np.ceil(rank).astype(int)
    frac = rank - lo
    r_lo = ordered[starts + lo]
    r_hi = ordered[starts + hi]
    return centroids, np.where(lo == hi, r_lo, r_lo * (1 - frac) + r_hi * frac)


def crowding_penalty(pts, radii, primary_groups, secondary_groups, *, kdtree) -> float:
    """Group-overlap penalty of the dense scorer, without its double loop."""
    primary_c, primary_r = _group_shapes(pts, radii, primary_groups)
    secondary_c, secondary_r = _group_shapes(pts, radii, secondary_groups)
    if secondary_c.shape[0] == 0:
        return 0.0
    centres = np.vstack((primary_c, secondary_c))
    extent = np.concatenate((primary_r, secondary_r))
    n_primary = primary_c.shape[0]
    largest_primary = float(primary_r.max()) if n_primary else 0.0
    largest_secondary = float(secondary_r.max())
    reach = max(
        CROWDING_CROSS_FACTOR * (largest_primary + largest_secondary),
        CROWDING_SECONDARY_FACTOR * 2.0 * largest_secondary,
    )
    pairs = kdtree(centres).query_pairs(r=reach, output_type="ndarray")
    if pairs.size == 0:
        return 0.0
    first, second = pairs[:, 0], pairs[:, 1]
    penalty = 0.0
    for mask, factor, weight in (
        ((first < n_primary) & (second >= n_primary), CROWDING_CROSS_FACTOR, 1.0),
        (first >= n_primary, CROWDING_SECONDARY_FACTOR, CROWDING_SECONDARY_WEIGHT),
    ):
        a, b = first[mask], second[mask]
        if a.size == 0:
            continue
        dist = np.sqrt(((centres[a] - centres[b]) ** 2).sum(axis=1))
        thresh = factor * (extent[a] + extent[b])
        hit = dist < thresh
        if hit.any():
            scaled = (thresh[hit] - dist[hit]) / np.maximum(thresh[hit], _THRESHOLD_FLOOR)
            penalty += weight * float(np.sum(scaled**2))
    return penalty


def score_sparse(
    ctx: SparseContext,
    weights: Mapping[str, float],
    view_vec,
    *,
    return_terms: bool = False,
):
    """Score one direction with the dense formula on candidate pairs only."""
    rotation = view_rotation(view_vec)
    sx = ctx.coords @ rotation[0]
    sy = ctx.coords @ rotation[1]
    depth = ctx.coords @ rotation[2]
    pts = np.stack([sx, sy], axis=1)
    primary = ctx.primary_index
    pairs = ctx.kdtree(pts).query_pairs(r=ctx.pair_radius, output_type="ndarray")
    robust_sep, close_contact = _contacts(ctx, pts, depth, pairs)
    terms = {
        "organic_plane": plane_coverage(pts[primary]),
        "organic_depth": depth_spread(depth[primary]),
        "aspect": float(aspect_ratio(sx, sy)),
        "robust_sep": robust_sep,
        "close_contact": close_contact,
        "occlusion": _occlusion(ctx, pts, depth, pairs),
        "cluster_crowding": crowding_penalty(
            pts,
            ctx.radii,
            ctx.primary_groups,
            ctx.secondary_groups,
            kdtree=ctx.kdtree,
        ),
        "elev_pen": float(elevation_penalty(view_vec)),
    }
    score = combine_terms(terms, weights)
    return (score, terms) if return_terms else score


__all__ = [
    "DENSE_ATOM_LIMIT",
    "POLICY_DENSE",
    "POLICY_FALLBACK",
    "POLICY_FEW_ATOMS",
    "POLICY_SPARSE",
    "POLICY_SUBSAMPLED",
    "SCALE_POLICY_VERSION",
    "SPARSE_ATOM_CAP",
    "SparseContext",
    "build_sparse_context",
    "kdtree_class",
    "policy_key",
    "score_sparse",
    "select_policy",
    "subsample_indices",
]
