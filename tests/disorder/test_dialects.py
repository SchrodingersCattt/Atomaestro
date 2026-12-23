"""Bonds stay inside one alternative, however the disorder is written."""

from __future__ import annotations

import collections

import pytest

import mat_viewer.agent as agent
from mat_viewer.transforms import apply_transforms

from ._cases import CASES, hydroxyl_rows, write_cif

# MCK says so when it loads any disordered file.
pytestmark = pytest.mark.filterwarnings(
    "ignore:Structure contains disorder:UserWarning"
)

_MODES = ("asymmetric_unit", "formula_unit", "unit_cell", "cluster")


def _components(atoms: dict, pairs) -> list[list]:
    parent = {index: index for index in atoms}

    def find(index):
        while parent[index] != index:
            index = parent[index]
        return index

    for i, j in pairs:
        parent[find(i)] = find(j)
    groups = collections.defaultdict(list)
    for index in atoms:
        groups[find(index)].append(atoms[index])
    return list(groups.values())


def _drawn(structure, mode):
    plan = agent.prepare_render(
        structure, view={"display": mode},
        render_spec={"fade_periodic_bonds": False},
    )
    atoms = {
        p.metadata["atom_index"]: p.metadata
        for p in plan.primitives if p.metadata["kind"] == "atom"
    }
    pairs = {
        tuple(sorted(p.metadata["atom_indices"]))
        for p in plan.primitives if p.metadata["kind"] == "bond"
    }
    return atoms, pairs


def _assert_whole_ethanols(atoms, pairs):
    for component in _components(atoms, pairs):
        assert sorted(a["element"] for a in component) == sorted("CCOHHHHHH")
        assert len({a["occupancy"] for a in component}) == 1
    assert len(pairs) == 8 * len(atoms) // 9
    assert all(a["is_disordered"] for a in atoms.values())


@pytest.fixture(scope="module", params=sorted(CASES))
def case(request, tmp_path_factory):
    rows, inversion, molecules = CASES[request.param]
    path = tmp_path_factory.mktemp("disorder") / f"{request.param}.cif"
    write_cif(path, rows, inversion=inversion)
    return agent.load_structure(path), molecules


@pytest.mark.parametrize("mode", _MODES)
def test_every_alternative_is_a_whole_molecule(case, mode):
    structure, molecules = case
    atoms, pairs = _drawn(structure, mode)
    _assert_whole_ethanols(atoms, pairs)
    found = len(atoms) // 9
    if mode == "unit_cell":
        # Boundary copies may add to a molecule cut by a cell face.
        assert found >= molecules
    if mode == "formula_unit":
        assert found == 1


def test_supercell_keeps_alternatives_apart(case):
    structure, _molecules = case
    scene = structure.frames[0].bundle.scene
    repeated = apply_transforms(scene, [{"kind": "repeat", "params": {"a": 2}}])
    atoms = {
        index: {"element": atom["elem"], "occupancy": atom["occ"], "is_disordered": True}
        for index, atom in enumerate(repeated["draw_atoms"])
    }
    _assert_whole_ethanols(atoms, [(b["i"], b["j"]) for b in repeated["bonds"]])


@pytest.mark.parametrize("groups", [(1, 2), (".", ".")], ids=["parts", "blank"])
@pytest.mark.parametrize("mode", _MODES)
def test_alternatives_bond_to_the_ordered_molecule(tmp_path, groups, mode):
    structure = agent.load_structure(
        write_cif(tmp_path / "hydroxyl.cif", hydroxyl_rows(groups))
    )
    atoms, pairs = _drawn(structure, mode)
    assert len(atoms) == 11 and len(pairs) == 10
    assert len(_components(atoms, pairs)) == 1
    degree = collections.Counter(i for pair in pairs for i in pair)
    split = {i for i, a in atoms.items() if a["is_disordered"]}
    assert sorted(atoms[i]["occupancy"] for i in split) == [.4, .4, .6, .6]
    for i, j in pairs:
        if i in split and j in split:
            assert atoms[i]["occupancy"] == atoms[j]["occupancy"]
    # The carbon carrying the split group bonds to both oxygen positions.
    carbons = [i for i, a in atoms.items() if a["element"] == "C"]
    assert sorted(degree[i] for i in carbons) == [4, 5]
