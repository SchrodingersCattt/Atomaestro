"""Size policy of the occlusion viewpoint scorer (#330).

Large inputs must take the bounded pair-sparse path, never the dense
``N x N`` scorer. No test here measures wall-clock time.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from mat_viewer.structure import molcrys_bridge
from mat_viewer.viewpoint import clear_view_cache
from mat_viewer.viewpoint import core
from mat_viewer.viewpoint import scale

_TERM_KEYS = (
    "organic_plane",
    "organic_depth",
    "aspect",
    "robust_sep",
    "close_contact",
    "occlusion",
    "cluster_crowding",
    "elev_pen",
)


def _forbid(name):
    def fail(*_args, **_kwargs):
        raise AssertionError(f"{name} is the dense N x N path and must not run")

    return fail


def _stub_molcrys(monkeypatch, *, molecule_size: int = 4) -> None:
    """Pass atoms straight through the MolCrysKit contract calls."""
    analysis = SimpleNamespace(bond_records=[])
    monkeypatch.setattr(molcrys_bridge, "analyze", lambda atoms, M, **_: analysis)
    monkeypatch.setattr(
        molcrys_bridge, "require_structure_contract", lambda value, **_: value
    )

    def provenance(atoms, _analysis):
        copied = [dict(atom) for atom in atoms]
        for index, atom in enumerate(copied):
            atom["_source_index"] = index
            atom["_source_molecule_index"] = index // molecule_size
        return copied

    monkeypatch.setattr(molcrys_bridge, "atoms_with_site_provenance", provenance)
    monkeypatch.setattr(
        molcrys_bridge,
        "select_formula_unit",
        lambda atoms, M, analysis=None: [dict(atom) for atom in atoms],
    )


def _grid_atoms(nx: int, ny: int, nz: int, spacing: float = 1.6) -> list[dict]:
    atoms = []
    for i in range(nx):
        for j in range(ny):
            for k in range(nz):
                atoms.append(
                    {
                        "label": f"C{len(atoms) + 1}",
                        "elem": "C",
                        "cart": np.array([i, j, k], dtype=float) * spacing,
                    }
                )
    return atoms


def test_policy_depends_only_on_the_scored_atom_count() -> None:
    limit, cap = scale.DENSE_ATOM_LIMIT, scale.SPARSE_ATOM_CAP
    assert scale.select_policy(3) == scale.POLICY_DENSE
    assert scale.select_policy(limit) == scale.POLICY_DENSE
    assert scale.select_policy(limit + 1) == scale.POLICY_SPARSE
    assert scale.select_policy(cap) == scale.POLICY_SPARSE
    assert scale.select_policy(cap + 1) == scale.POLICY_SUBSAMPLED
    assert scale.select_policy(limit, kdtree_available=False) == scale.POLICY_DENSE
    assert scale.select_policy(limit + 1, kdtree_available=False) == scale.POLICY_FALLBACK

    kept = scale.subsample_indices(5000)
    assert len(kept) <= cap
    assert np.array_equal(kept, scale.subsample_indices(5000))
    assert kept[0] == 0 and len(set(np.diff(kept).tolist())) == 1
    assert np.array_equal(scale.subsample_indices(10), np.arange(10))


@pytest.mark.parametrize("overlapping_groups", [False, True])
def test_pair_sparse_scorer_matches_the_dense_scorer(overlapping_groups: bool) -> None:
    pytest.importorskip("scipy.spatial")
    rng = np.random.default_rng(330)
    count = 60
    coords = rng.uniform(0.0, 9.0, size=(count, 3))
    radii = rng.uniform(0.6, 1.1, size=count)
    anion_clusters = [list(range(start, start + 5)) for start in range(30, 60, 5)]
    if overlapping_groups:
        # The scorer's "no primary group" fallback: every atom is primary.
        org_clusters = [list(range(count))]
    else:
        org_clusters = [list(range(start, start + 6)) for start in range(0, 30, 6)]
    org_pos = sorted({index for group in org_clusters for index in group})
    anion_pos = sorted({index for group in anion_clusters for index in group})
    excluded = core._build_pair_exclusions(
        count, [(index, index + 1) for index in range(0, count - 1, 2)]
    )
    weights = core._resolve_view_score_weights(None)
    context = scale.build_sparse_context(
        coords, radii, org_pos, anion_pos, org_clusters, anion_clusters, excluded
    )
    pair_weights = core._build_pair_weight_matrix(count, org_pos, anion_pos)
    mask = core._build_excluded_mask(count, excluded)

    for view in (
        (1.0, 0.0, 0.0),
        (0.0, 1.0, 0.0),
        (0.0, 0.0, 1.0),
        (1.0, 1.0, 1.0),
        (0.3, -0.8, 0.5),
        (-0.6, 0.2, -0.77),
    ):
        vector = np.asarray(view, dtype=float)
        dense_score, dense_terms = core._score_auto_view(
            coords,
            radii,
            org_pos,
            anion_pos,
            org_clusters,
            anion_clusters,
            excluded,
            weights,
            vector,
            pair_weight_matrix=pair_weights,
            excluded_mask=mask,
            return_terms=True,
        )
        sparse_score, sparse_terms = scale.score_sparse(
            context, weights, vector, return_terms=True
        )
        assert dense_terms["occlusion"] > 0.0
        for key in _TERM_KEYS:
            assert sparse_terms[key] == pytest.approx(
                dense_terms[key], rel=1e-9, abs=1e-12
            ), key
        assert sparse_score == pytest.approx(dense_score, rel=1e-9, abs=1e-12)


def test_large_grid_takes_the_bounded_subsampled_path(monkeypatch) -> None:
    _stub_molcrys(monkeypatch)
    for name in ("_score_auto_view", "_build_pair_weight_matrix", "_build_excluded_mask"):
        monkeypatch.setattr(core, name, _forbid(name))
    monkeypatch.setattr(scale, "kdtree_class", lambda: object)
    scored_sizes: list[int] = []

    def counting_scorer(context, weights, view_vec, *, return_terms=False):
        scored_sizes.append(len(context.coords))
        vector = np.asarray(view_vec, dtype=float)
        score = float(vector[0] - 0.1 * abs(vector[2]))
        terms = dict.fromkeys(_TERM_KEYS, 0.0)
        return (score, terms) if return_terms else score

    monkeypatch.setattr(scale, "score_sparse", counting_scorer)
    atoms = _grid_atoms(16, 16, 12)
    assert len(atoms) > scale.SPARSE_ATOM_CAP
    clear_view_cache()

    result = core.search_view_direction(atoms, np.eye(3) * 40.0, None)

    assert result.scale_policy == scale.POLICY_SUBSAMPLED
    assert result.scored_atom_count <= scale.SPARSE_ATOM_CAP
    assert result.exclusions["subsampled_out"] == len(atoms) - result.scored_atom_count
    assert set(scored_sizes) == {result.scored_atom_count}
    grid, refine_top, offsets = scale.search_settings(result.scale_policy)
    bound = 6 + grid[0] * grid[1] + refine_top * len(offsets) ** 2
    # One extra call scores the chosen direction's terms, one the reference.
    assert result.candidates_scored <= bound
    assert len(scored_sizes) == result.candidates_scored + 2
    assert any("to bound the search" in item for item in result.warnings)

    clear_view_cache()
    again = core.search_view_direction(atoms, np.eye(3) * 40.0, None)
    assert again.direction == result.direction


def test_mid_size_set_uses_kdtree_pairs_deterministically(monkeypatch) -> None:
    pytest.importorskip("scipy.spatial")
    _stub_molcrys(monkeypatch)
    monkeypatch.setattr(scale, "DENSE_ATOM_LIMIT", 8)
    monkeypatch.setattr(core, "_score_auto_view", _forbid("_score_auto_view"))
    atoms = _grid_atoms(4, 4, 3)
    clear_view_cache()

    first = core.search_view_direction(atoms, np.eye(3) * 20.0, None)
    clear_view_cache()
    second = core.search_view_direction(atoms, np.eye(3) * 20.0, None)

    assert first.scale_policy == scale.POLICY_SPARSE
    assert first.scored_atom_count == len(atoms)
    assert first.direction == second.direction
    assert first.up == second.up
    assert np.isclose(np.linalg.norm(first.direction), 1.0)


def test_missing_kdtree_falls_back_to_the_largest_face(monkeypatch) -> None:
    _stub_molcrys(monkeypatch)
    monkeypatch.setattr(scale, "DENSE_ATOM_LIMIT", 8)
    monkeypatch.setattr(scale, "kdtree_class", lambda: None)
    monkeypatch.setattr(core, "_score_auto_view", _forbid("_score_auto_view"))
    atoms = _grid_atoms(4, 4, 3)
    clear_view_cache()

    result = core.search_view_direction(atoms, np.diag([30.0, 40.0, 50.0]), None)

    assert result.scale_policy == scale.POLICY_FALLBACK
    assert result.direction == pytest.approx((1.0, 0.0, 0.0))
    assert any("cKDTree" in item for item in result.warnings)
