"""A finite molecule stays whole in the default unit-cell packing at any length.

A component with periodic rank 0 has no nonzero translation cycle. The
extent of its coordinates says how long the molecule is, not whether it
repeats, so a chain that covers more than one lattice period is still drawn
as complete copies. A positive-rank network, a site without rank
information, and the explicit strict wrap keep their established behaviour.

Every structure is the synthetic nine-site zigzag below. It is a geometric
fixture and not a published structure.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from mat_viewer.loader import build_bundle_scene, load_structure_input
from mat_viewer.loader.periodic_unwrap import unwrap_from_bond_records
from mat_viewer.render.boundary_replicas import expand_boundary_replicas
from mat_viewer.render.contracts import RenderSpec, ViewSpec
from mat_viewer.render.planning import prepare_render
from tests.fixtures.periodic_bond_images import write_extxyz

_SITES = 9
_CELL_B = 15.0
_CELL_C = 12.0
_STEP_A = 1.15
_ATOL = 1e-6
_CONSECUTIVE = [(index, index + 1) for index in range(_SITES - 1)]
# Cell a of the report (chain covers 1.42 periods) and of its control (0.92).
_LONG_CELL_A = 6.5
_SHORT_CELL_A = 10.0
_WRAPPED = pytest.mark.parametrize("wrapped", [False, True], ids=["unwrapped", "wrapped"])


def _chain_cartesian() -> np.ndarray:
    """Continuous zigzag, in angstrom, that crosses the a faces of both cells."""
    index = np.arange(_SITES)
    return np.column_stack(
        (
            -1.45 + _STEP_A * index,
            4.0 + 0.8 * index,
            np.where(index % 2 == 0, 6.0, 6.6),
        )
    )


def _lattice(a: float) -> np.ndarray:
    return np.diag([a, _CELL_B, _CELL_C])


def _continuous_fractions(a: float) -> np.ndarray:
    return _chain_cartesian() @ np.linalg.inv(_lattice(a))


def _write_chain(tmp_path: Path, a: float, *, wrapped: bool) -> Path:
    fractional = _continuous_fractions(a)
    if wrapped:
        fractional = np.mod(fractional, 1.0)
    state = "wrapped" if wrapped else "unwrapped"
    return write_extxyz(tmp_path / f"chain_{a:g}_{state}.extxyz", fractional, _lattice(a))


def _scene(path: Path, *, replicas: bool):
    loaded = load_structure_input(path)
    scene = build_bundle_scene(
        loaded.frames[0].bundle,
        display_mode="unit_cell",
        show_hydrogen=True,
        include_boundary_replicas=replicas,
        include_cross_boundary_bond_endpoints=True,
    )
    return loaded, scene


def _centres(scene) -> list[np.ndarray]:
    return [np.asarray(atom["cart"], dtype=float) for atom in scene["draw_atoms"]]


def _bond_midpoints(scene) -> list[np.ndarray]:
    return [
        0.5
        * (
            np.asarray(bond["start"], dtype=float)
            + np.asarray(bond["end"], dtype=float)
        )
        for bond in scene["bonds"]
    ]


def _assert_same_points(first, second) -> None:
    assert len(first) == len(second)
    unused = [np.asarray(point, dtype=float) for point in second]
    for point in first:
        for index, other in enumerate(unused):
            if np.allclose(point, other, rtol=0.0, atol=_ATOL):
                del unused[index]
                break
        else:
            pytest.fail(f"no matching point for {point}")


def _copies(scene) -> list[tuple[int, list[tuple[int, int]]]]:
    """Connected drawn copies as ``(site count, sorted source-index bonds)``."""
    atoms = scene["draw_atoms"]
    parent = list(range(len(atoms)))

    def find(item: int) -> int:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    for bond in scene["bonds"]:
        parent[find(int(bond["i"]))] = find(int(bond["j"]))
    sizes: dict[int, int] = {}
    pairs: dict[int, list[tuple[int, int]]] = {}
    for index in range(len(atoms)):
        sizes[find(index)] = sizes.get(find(index), 0) + 1
    for bond in scene["bonds"]:
        left = int(atoms[int(bond["i"])]["_source_index"])
        right = int(atoms[int(bond["j"])]["_source_index"])
        pairs.setdefault(find(int(bond["i"])), []).append(tuple(sorted((left, right))))
    return [(sizes[root], sorted(pairs.get(root, []))) for root in sorted(sizes)]


@_WRAPPED
@pytest.mark.parametrize(
    "a, copies",
    [(_LONG_CELL_A, 3), (_SHORT_CELL_A, 2)],
    ids=["long_chain", "short_control"],
)
def test_default_packing_draws_each_rank_zero_copy_whole(
    tmp_path: Path, a: float, copies: int, wrapped: bool
) -> None:
    _loaded, scene = _scene(_write_chain(tmp_path, a, wrapped=wrapped), replicas=True)

    assert scene["connectivity_regime"] == "molecular"
    assert scene["connectivity_rank"] == 0
    assert not any(atom.get("_cell_spanning_component") for atom in scene["draw_atoms"])
    drawn = _copies(scene)
    assert len(drawn) == copies, drawn
    for sites, bonds in drawn:
        assert sites == _SITES
        assert bonds == _CONSECUTIVE


@pytest.mark.parametrize("a", [_LONG_CELL_A, _SHORT_CELL_A])
def test_wrapped_and_unwrapped_input_draw_the_same_packing(
    tmp_path: Path, a: float
) -> None:
    _, plain = _scene(_write_chain(tmp_path, a, wrapped=False), replicas=True)
    _, folded = _scene(_write_chain(tmp_path, a, wrapped=True), replicas=True)

    _assert_same_points(_centres(plain), _centres(folded))
    _assert_same_points(_bond_midpoints(plain), _bond_midpoints(folded))
    assert len(plain["bonds"]) == len(folded["bonds"])


@_WRAPPED
def test_render_plan_draws_every_site_of_every_copy(
    tmp_path: Path, wrapped: bool
) -> None:
    loaded, scene = _scene(
        _write_chain(tmp_path, _LONG_CELL_A, wrapped=wrapped), replicas=True
    )
    plan = prepare_render(
        loaded,
        view=ViewSpec(display="unit_cell", include_boundary_replicas=True),
        render=RenderSpec(
            representation="ball_stick",
            show_hydrogen=True,
            show_cell=True,
            show_axes=False,
            show_labels=False,
            sphere_detail=(4, 6),
            cylinder_sides=6,
        ),
    )
    drawn = [
        np.asarray(primitive.metadata["_raster_center"], dtype=float)
        for primitive in plan.primitives
        if primitive.metadata.get("kind") == "atom"
    ]
    assert len(drawn) == 3 * _SITES
    _assert_same_points(drawn, _centres(scene))


@_WRAPPED
def test_strict_wrap_remains_the_explicit_way_to_cut_the_chain(
    tmp_path: Path, wrapped: bool
) -> None:
    _loaded, scene = _scene(
        _write_chain(tmp_path, _LONG_CELL_A, wrapped=wrapped), replicas=False
    )

    assert scene["unit_cell_boundary_replicas"] is False
    home = sorted(
        (
            atom
            for atom in scene["draw_atoms"]
            if not atom.get("_is_boundary_replica")
            and not atom.get("_is_bonded_image_replica")
        ),
        key=lambda atom: int(atom["_source_index"]),
    )
    assert len(home) == _SITES
    fractions = np.asarray([atom["frac"] for atom in home], dtype=float)
    assert np.all(fractions >= -_ATOL)
    assert np.all(fractions <= 1.0 + _ATOL)
    steps = np.linalg.norm(np.diff([atom["cart"] for atom in home], axis=0), axis=1)
    assert np.max(steps) > 3.0


# ── unwrap from signed bond records ────────────────────────────────────────


def _chain_atoms(fractional: np.ndarray, a: float) -> list[dict]:
    matrix = _lattice(a)
    return [
        {"elem": "C", "frac": np.array(frac, dtype=float), "cart": frac @ matrix}
        for frac in fractional
    ]


def _chain_analysis(shifts: list[tuple[int, int, int]]) -> SimpleNamespace:
    return SimpleNamespace(
        mol_indices=[list(range(len(shifts) + 1))],
        bond_records=[
            {"left": index, "right": index + 1, "right_image_shift": list(shift)}
            for index, shift in enumerate(shifts)
        ],
    )


@pytest.mark.parametrize("a", [_LONG_CELL_A, _SHORT_CELL_A])
def test_unwrap_joins_a_wrapped_rank_zero_chain_whatever_its_extent(a: float) -> None:
    continuous = _continuous_fractions(a)
    wrapped = np.mod(continuous, 1.0)
    cells = np.floor(continuous).astype(int)
    shifts = [tuple(int(value) for value in cells[k + 1] - cells[k]) for k in range(8)]

    out = unwrap_from_bond_records(
        _chain_atoms(wrapped, a), _lattice(a), _chain_analysis(shifts)
    )

    assert np.ptp(continuous[:, 0]) > 0.9
    assert all(atom["_unwrapped"] for atom in out)
    assert {atom["_source_molecule_index"] for atom in out} == {0}
    joined = np.asarray([atom["frac"] for atom in out], dtype=float)
    np.testing.assert_allclose(joined[0], wrapped[0], atol=_ATOL)
    np.testing.assert_allclose(joined - joined[0], continuous - continuous[0], atol=_ATOL)
    np.testing.assert_allclose(
        [atom["cart"] for atom in out], joined @ _lattice(a), atol=_ATOL
    )


def test_unwrap_keeps_a_chain_that_is_already_continuous() -> None:
    continuous = _continuous_fractions(_LONG_CELL_A)

    out = unwrap_from_bond_records(
        _chain_atoms(continuous, _LONG_CELL_A),
        _lattice(_LONG_CELL_A),
        _chain_analysis([(0, 0, 0)] * 8),
    )

    assert all(atom["_unwrapped"] for atom in out)
    np.testing.assert_allclose([atom["frac"] for atom in out], continuous, atol=_ATOL)


def test_unwrap_leaves_a_periodic_network_on_its_stored_images() -> None:
    fractional = np.array(
        [[0.0, 0.5, 0.5], [0.25, 0.5, 0.5], [0.5, 0.5, 0.5], [0.75, 0.5, 0.5]]
    )
    analysis = _chain_analysis([(0, 0, 0)] * 3)
    analysis.bond_records.append(
        {"left": 3, "right": 0, "right_image_shift": [1, 0, 0]}
    )

    out = unwrap_from_bond_records(
        _chain_atoms(fractional, 6.16), _lattice(6.16), analysis
    )

    assert not any(atom["_unwrapped"] for atom in out)
    assert not any("_source_molecule_index" in atom for atom in out)
    np.testing.assert_allclose([atom["frac"] for atom in out], fractional)


# ── span decision of expand_boundary_replicas ──────────────────────────────


def _fragment(fractions, *, rank=None) -> list[dict]:
    atoms = []
    for index, x in enumerate(fractions):
        atom = {
            "elem": "C",
            "frac": np.array([x, 0.5, 0.5]),
            "cart": np.array([10.0 * x, 5.0, 5.0]),
            "_source_index": index,
            "_source_molecule_index": 0,
        }
        if rank is not None:
            atom["_periodic_component_rank"] = rank
        atoms.append(atom)
    return atoms


def _spanning(shown) -> list[bool]:
    return [bool(atom.get("_cell_spanning_component")) for atom in shown]


def test_rank_zero_chain_longer_than_a_period_is_copied_whole() -> None:
    matrix = _lattice(_LONG_CELL_A)
    atoms = [
        {
            "elem": "C",
            "frac": np.array(frac),
            "cart": frac @ matrix,
            "_source_index": index,
            "_source_molecule_index": 0,
            "_periodic_component_rank": 0,
        }
        for index, frac in enumerate(_continuous_fractions(_LONG_CELL_A))
    ]

    shown = expand_boundary_replicas(atoms, matrix, ranked_components=True)

    assert len(shown) == 3 * _SITES
    assert not any(_spanning(shown))
    for shift in ((0, 0, 0), (-1, 0, 0), (-2, 0, 0)):
        copy = sorted(
            (atom for atom in shown if tuple(atom["image_shift"]) == shift),
            key=lambda atom: atom["_source_index"],
        )
        assert [atom["_source_index"] for atom in copy] == list(range(_SITES))
        np.testing.assert_allclose(
            np.diff([atom["cart"][0] for atom in copy]), _STEP_A, atol=_ATOL
        )


@pytest.mark.parametrize("ranked", [False, True])
def test_positive_rank_network_stays_on_wrapped_sites(ranked: bool) -> None:
    shown = expand_boundary_replicas(
        _fragment((0.30, 0.45), rank=1), np.eye(3) * 10.0, ranked_components=ranked
    )

    assert len(shown) == 2
    assert all(_spanning(shown))
    assert not any(atom.get("_is_boundary_replica") for atom in shown)


def test_one_positive_rank_site_makes_the_whole_component_a_network() -> None:
    atoms = _fragment((0.30, 0.45, 0.60), rank=0)
    atoms[1]["_periodic_component_rank"] = 2

    shown = expand_boundary_replicas(atoms, np.eye(3) * 10.0, ranked_components=True)

    assert all(_spanning(shown))


def test_missing_rank_falls_back_to_the_extent_of_the_fragment() -> None:
    long_fragment = (0.1, 0.45, 0.8, 1.15)
    short_fragment = (0.30, 0.45, 0.60)
    matrix = np.eye(3) * 10.0

    assert all(_spanning(expand_boundary_replicas(_fragment(long_fragment), matrix)))
    assert not any(_spanning(expand_boundary_replicas(_fragment(short_fragment), matrix)))


def test_caller_that_vouches_for_ranks_overrides_the_extent_fallback() -> None:
    shown = expand_boundary_replicas(
        _fragment((0.1, 0.45, 0.8, 1.15)), np.eye(3) * 10.0, ranked_components=True
    )

    assert not any(_spanning(shown))
