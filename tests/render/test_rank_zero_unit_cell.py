"""A finite molecule stays whole in the default unit-cell packing at any length.

A component with periodic rank 0 has no nonzero translation cycle. The
extent of its coordinates says how long the molecule is, not whether it
repeats, so a chain that covers more than one lattice period is still drawn
as complete copies. A positive-rank network, a site without rank
information, and the explicit strict wrap keep their established behaviour.

Every structure is synthetic: the nine-site zigzag below, a six-membered ring,
and a short periodic chain. They are geometric fixtures and not published
structures.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import gemmi
import numpy as np
import pytest

import mat_viewer.scene.core as scene_core
from mat_viewer.loader import build_bundle_scene, load_structure_input
from mat_viewer.loader.periodic_unwrap import unwrap_from_bond_records
from mat_viewer.render.boundary_replicas import expand_boundary_replicas
from mat_viewer.render.contracts import RenderSpec, ViewSpec
from mat_viewer.render.display_modes import uses_continuous_atoms
from mat_viewer.render.planning import prepare_render
from mat_viewer.scene import build_scene_from_atoms, scene_ops
from mat_viewer.structure.periodic_unwrap import molecule_members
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


def _write_structure(
    path: Path,
    positions,
    lattice,
    species: list[str],
    *,
    wrapped: bool = False,
    translations=None,
) -> Path:
    """Write Cartesian ``positions`` (angstrom) as one periodic ExtXYZ frame.

    ``translations`` adds an integer lattice translation to each site and
    ``wrapped`` folds every site into the home cell. Both describe the same
    periodic structure as the plain positions.
    """
    fractional = np.asarray(positions, dtype=float) @ np.linalg.inv(lattice)
    if translations is not None:
        fractional = fractional + np.asarray(translations, dtype=float)
    if wrapped:
        fractional = np.mod(fractional, 1.0)
    return write_extxyz(path, fractional, lattice, species)


def _write_chain(tmp_path: Path, a: float, *, wrapped: bool) -> Path:
    state = "wrapped" if wrapped else "unwrapped"
    return _write_structure(
        tmp_path / f"chain_{a:g}_{state}.extxyz",
        _chain_cartesian(),
        _lattice(a),
        ["C"] * _SITES,
        wrapped=wrapped,
    )


def _triclinic_lattice() -> np.ndarray:
    """Rows are the lattice vectors; the chain covers 1.25 periods along a."""
    return np.array([[_LONG_CELL_A, 0.0, 0.0], [2.5, 14.8, 0.0], [1.2, 2.0, 11.6]])


_RING_SITES = 6
_RING_BONDS = sorted(
    tuple(sorted((index, (index + 1) % _RING_SITES))) for index in range(_RING_SITES)
)
_NETWORK_SITES = 5
_NETWORK_SPACING = _LONG_CELL_A / _NETWORK_SITES


def _ring_cartesian() -> np.ndarray:
    """Regular hexagon, 1.4 angstrom a side, with two vertices at x = 0.2."""
    angles = np.radians(90.0 + 60.0 * np.arange(_RING_SITES))
    return np.column_stack(
        (
            0.2 + 1.4 * np.cos(angles),
            5.0 + 1.4 * np.sin(angles),
            np.full(_RING_SITES, 5.0),
        )
    )


def _chain_and_network_cartesian() -> np.ndarray:
    """The zigzag plus a chain of N sites that closes on itself along a."""
    index = np.arange(_NETWORK_SITES)
    network = np.column_stack(
        (
            0.4 + _NETWORK_SPACING * index,
            np.full(_NETWORK_SITES, 13.5),
            np.full(_NETWORK_SITES, 6.0),
        )
    )
    return np.vstack((_chain_cartesian(), network))


# name -> (positions, lattice, species) for the equivalence and invariance runs.
_STRUCTURES = {
    "long_chain": lambda: (
        _chain_cartesian(), _lattice(_LONG_CELL_A), ["C"] * _SITES
    ),
    "short_control": lambda: (
        _chain_cartesian(), _lattice(_SHORT_CELL_A), ["C"] * _SITES
    ),
    "triclinic_chain": lambda: (
        _chain_cartesian(), _triclinic_lattice(), ["C"] * _SITES
    ),
    "ring": lambda: (
        _ring_cartesian(), np.eye(3) * 10.0, ["C"] * _RING_SITES
    ),
    "chain_and_network": lambda: (
        _chain_and_network_cartesian(),
        _lattice(_LONG_CELL_A),
        ["C"] * _SITES + ["N"] * _NETWORK_SITES,
    ),
}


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


def _assert_same_packing(first, second) -> None:
    """Same drawn atom centres and bond midpoints, as sets."""
    _assert_same_points(_centres(first), _centres(second))
    _assert_same_points(_bond_midpoints(first), _bond_midpoints(second))


def _copies(scene, element: str | None = None) -> list[tuple[int, list[tuple[int, int]]]]:
    """Connected drawn copies as ``(site count, sorted source-index bonds)``.

    ``element`` restricts the count to the sites of that element, so one
    component can be read apart from another in the same scene.
    """
    atoms = scene["draw_atoms"]
    kept = [
        index
        for index, atom in enumerate(atoms)
        if element is None or atom["elem"] == element
    ]
    parent = {index: index for index in kept}

    def find(item: int) -> int:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    bonds = [
        bond
        for bond in scene["bonds"]
        if int(bond["i"]) in parent and int(bond["j"]) in parent
    ]
    for bond in bonds:
        parent[find(int(bond["i"]))] = find(int(bond["j"]))
    sizes: dict[int, int] = {}
    pairs: dict[int, list[tuple[int, int]]] = {}
    for index in kept:
        sizes[find(index)] = sizes.get(find(index), 0) + 1
    for bond in bonds:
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


# ── direct scene API ───────────────────────────────────────────────────────

_DIRECT_PRESET = {"style": {"show_labels": False, "show_axes": False}}


def _direct_scene(a: float, *, wrapped: bool, **kwargs):
    """``build_scene_from_atoms`` on the chain, with no loader images."""
    lattice = _lattice(a)
    fractional = _continuous_fractions(a)
    if wrapped:
        fractional = np.mod(fractional, 1.0)
    atoms = [
        {
            "label": f"C{index + 1}",
            "elem": "C",
            "frac": np.array(frac, dtype=float),
            "cart": frac @ lattice,
            "occ": 1.0,
            "dg": ".",
            "da": ".",
        }
        for index, frac in enumerate(fractional)
    ]
    return build_scene_from_atoms(
        name="direct_chain",
        title="Direct chain",
        atoms=atoms,
        cell=gemmi.UnitCell(a, _CELL_B, _CELL_C, 90.0, 90.0, 90.0),
        M=lattice,
        R=np.eye(3),
        ops=scene_ops(),
        preset=_DIRECT_PRESET,
        **{"display_mode": "unit_cell", **kwargs},
    )


@_WRAPPED
@pytest.mark.parametrize(
    "a, copies",
    [(_LONG_CELL_A, 3), (_SHORT_CELL_A, 2)],
    ids=["long_chain", "short_control"],
)
def test_direct_scene_api_draws_the_same_packing_as_the_bundle_api(
    tmp_path: Path, a: float, copies: int, wrapped: bool
) -> None:
    _loaded, bundled = _scene(_write_chain(tmp_path, a, wrapped=wrapped), replicas=True)

    direct = _direct_scene(a, wrapped=wrapped)

    assert len(direct["draw_atoms"]) == copies * _SITES
    _assert_same_packing(direct, bundled)
    for sites, bonds in _copies(direct):
        assert sites == _SITES
        assert bonds == _CONSECUTIVE


def test_direct_scene_api_unwraps_with_the_analysis_it_is_given(tmp_path: Path) -> None:
    loaded, bundled = _scene(
        _write_chain(tmp_path, _LONG_CELL_A, wrapped=True), replicas=True
    )
    bundle = loaded.frames[0].bundle

    direct = build_scene_from_atoms(
        name="reused_analysis",
        title="Reused analysis",
        atoms=bundle.raw_atoms,
        cell=bundle.cell,
        M=bundle.M,
        R=np.eye(3),
        display_mode="unit_cell",
        ops=scene_ops(),
        preset=_DIRECT_PRESET,
        molcrys_analysis=bundle.molcrys_analysis,
    )

    _assert_same_packing(direct, bundled)


def test_scene_assembly_unwraps_only_images_it_was_not_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    real = scene_core.unwrap_from_bond_records

    def counted(*args, **kwargs):
        calls.append("unwrap")
        return real(*args, **kwargs)

    monkeypatch.setattr(scene_core, "unwrap_from_bond_records", counted)

    _scene(_write_chain(tmp_path, _LONG_CELL_A, wrapped=True), replicas=True)
    assert calls == [], "the bundle path brings the loader's images"

    _direct_scene(_LONG_CELL_A, wrapped=True)
    assert len(calls) == 1

    _direct_scene(_LONG_CELL_A, wrapped=True, include_boundary_replicas=False)
    _direct_scene(_LONG_CELL_A, wrapped=True, display_mode="cluster")
    assert len(calls) == 1, "the strict wrap and cluster read other atom lists"


@pytest.mark.parametrize(
    "display_mode, replicas, expected",
    [
        ("unit_cell", True, True),
        ("unit_cell", False, False),
        ("asymmetric_unit", True, True),
        ("cluster", True, False),
        ("formula_unit", True, False),
    ],
)
def test_only_packing_modes_read_continuous_molecule_images(
    display_mode: str, replicas: bool, expected: bool
) -> None:
    assert uses_continuous_atoms(display_mode, replicas) is expected


def test_molecule_members_reads_mol_indices_or_site_records() -> None:
    assert molecule_members(SimpleNamespace(mol_indices=[(0, 1), [2]])) == [[0, 1], [2]]
    sites = tuple(
        SimpleNamespace(global_index=index, molecule_index=molecule)
        for index, molecule in enumerate([1, 0, 1, 3])
    )
    assert molecule_members(SimpleNamespace(site_records=sites)) == [[1], [0, 2], [], [3]]


def test_unwrap_with_site_record_membership_matches_mol_indices() -> None:
    continuous = _continuous_fractions(_LONG_CELL_A)
    wrapped = np.mod(continuous, 1.0)
    cells = np.floor(continuous).astype(int)
    shifts = [tuple(int(value) for value in cells[k + 1] - cells[k]) for k in range(8)]
    by_indices = _chain_analysis(shifts)
    by_sites = SimpleNamespace(
        site_records=tuple(
            SimpleNamespace(global_index=index, molecule_index=0)
            for index in range(_SITES)
        ),
        bond_records=by_indices.bond_records,
    )

    first = unwrap_from_bond_records(
        _chain_atoms(wrapped, _LONG_CELL_A), _lattice(_LONG_CELL_A), by_indices
    )
    second = unwrap_from_bond_records(
        _chain_atoms(wrapped, _LONG_CELL_A), _lattice(_LONG_CELL_A), by_sites
    )

    assert all(atom["_unwrapped"] for atom in second)
    np.testing.assert_allclose(
        [atom["frac"] for atom in second], [atom["frac"] for atom in first]
    )


# ── ring, triclinic cell, mixed cell, image-assignment invariance ──────────


@_WRAPPED
def test_closed_ring_with_zero_net_translation_is_drawn_whole(
    tmp_path: Path, wrapped: bool
) -> None:
    positions, lattice, species = _STRUCTURES["ring"]()
    path = _write_structure(
        tmp_path / f"ring_{wrapped}.extxyz", positions, lattice, species, wrapped=wrapped
    )

    _loaded, scene = _scene(path, replicas=True)

    assert scene["connectivity_regime"] == "molecular"
    assert scene["connectivity_rank"] == 0
    drawn = _copies(scene)
    assert drawn
    for sites, bonds in drawn:
        assert sites == _RING_SITES
        assert bonds == _RING_BONDS
    assert len(scene["draw_atoms"]) == _RING_SITES * len(drawn)


@_WRAPPED
def test_long_chain_in_a_triclinic_cell_is_drawn_whole(
    tmp_path: Path, wrapped: bool
) -> None:
    positions, lattice, species = _STRUCTURES["triclinic_chain"]()
    fractional = positions @ np.linalg.inv(lattice)
    assert np.ptp(fractional[:, 0]) > 1.0
    path = _write_structure(
        tmp_path / f"triclinic_{wrapped}.extxyz", positions, lattice, species, wrapped=wrapped
    )

    _loaded, scene = _scene(path, replicas=True)

    assert scene["connectivity_regime"] == "molecular"
    drawn = _copies(scene)
    assert drawn
    for sites, bonds in drawn:
        assert sites == _SITES
        assert bonds == _CONSECUTIVE
    assert len(scene["draw_atoms"]) == _SITES * len(drawn)


@_WRAPPED
def test_finite_chain_beside_a_rank_one_network_is_drawn_whole(
    tmp_path: Path, wrapped: bool
) -> None:
    positions, lattice, species = _STRUCTURES["chain_and_network"]()
    path = _write_structure(
        tmp_path / f"mixed_{wrapped}.extxyz", positions, lattice, species, wrapped=wrapped
    )

    _loaded, scene = _scene(path, replicas=True)

    assert scene["connectivity_regime"] == "extended"
    assert scene["connectivity_rank"] == 1
    chain = _copies(scene, "C")
    assert len(chain) == 3
    for sites, bonds in chain:
        assert sites == _SITES
        assert bonds == _CONSECUTIVE
    atoms = scene["draw_atoms"]
    network = [atom for atom in atoms if atom["elem"] == "N"]
    assert len(network) == _NETWORK_SITES
    for atom in network:
        fractional = np.asarray(atom["frac"], dtype=float)
        assert np.all(fractional >= -_ATOL)
        assert np.all(fractional <= 1.0 + _ATOL)
        assert not atom.get("_is_boundary_replica")
    lengths = [
        float(
            np.linalg.norm(
                np.asarray(bond["end"], dtype=float)
                - np.asarray(bond["start"], dtype=float)
            )
        )
        for bond in scene["bonds"]
        if atoms[int(bond["i"])]["elem"] == "N" and atoms[int(bond["j"])]["elem"] == "N"
    ]
    assert lengths
    assert all(abs(length - _NETWORK_SPACING) < 0.05 for length in lengths)


@pytest.mark.parametrize("name", ["triclinic_chain", "ring", "chain_and_network"])
def test_wrapped_input_draws_the_same_packing_as_continuous_input(
    tmp_path: Path, name: str
) -> None:
    positions, lattice, species = _STRUCTURES[name]()
    plain = _write_structure(tmp_path / "plain.extxyz", positions, lattice, species)
    folded = _write_structure(
        tmp_path / "folded.extxyz", positions, lattice, species, wrapped=True
    )

    _assert_same_packing(_scene(plain, replicas=True)[1], _scene(folded, replicas=True)[1])


@pytest.mark.parametrize("seed", [0, 1, 2])
@pytest.mark.parametrize("name", list(_STRUCTURES))
def test_independent_image_choices_do_not_change_the_packing(
    tmp_path: Path, name: str, seed: int
) -> None:
    positions, lattice, species = _STRUCTURES[name]()
    translations = np.random.default_rng(seed).integers(-2, 3, size=(len(positions), 3))
    assert np.any(translations != 0)
    reference = _write_structure(tmp_path / "reference.extxyz", positions, lattice, species)
    shifted = _write_structure(
        tmp_path / "shifted.extxyz", positions, lattice, species, translations=translations
    )

    _assert_same_packing(_scene(reference, replicas=True)[1], _scene(shifted, replicas=True)[1])
