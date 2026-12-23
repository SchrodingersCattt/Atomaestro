"""Every alternative MolCrysKit reports is drawn with its occupancy."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

import mat_viewer.agent as agent
from mat_viewer import disorder
from mat_viewer.loader.core import _fragment_table_from_atoms
from mat_viewer.loader.disorder import _resolve_alternatives
from mat_viewer.structure.disorder_status import NO_DISORDER, DisorderResolution

pytestmark = pytest.mark.filterwarnings(
    "ignore:Structure contains disorder:UserWarning"
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
# COD 7128430: parts in two assemblies, which the old detectors did not see.
TWO_ASSEMBLIES = FIXTURES / "cod_7128430.cif"


def test_parts_in_several_assemblies_are_drawn_with_their_occupancy():
    structure = agent.load_structure(str(TWO_ASSEMBLIES))
    bundle = structure.frames[0].bundle
    atoms = bundle.raw_atoms
    partial = [
        index
        for index, atom in enumerate(atoms)
        if disorder.is_resolved(atom) and disorder.occupancy(atom) < 0.999
    ]
    assert partial
    assert all(atoms[index]["is_disordered"] for index in partial)
    assert all("_is_minor" in atoms[index] for index in partial)
    assert bundle.disorder_resolution["status"] == "candidates"

    view = agent.prepare_render(structure, view={"display": "unit_cell"}).viewports[0]
    drawn = set()
    for primitive in view.primitives:
        metadata = primitive.metadata
        if metadata.get("kind") == "atom":
            index = metadata["source_index"]
            drawn.add(index)
            expected = disorder.occupancy(atoms[index])
        elif metadata.get("kind") == "bond":
            expected = min(
                [
                    disorder.occupancy(atoms[index])
                    for index in metadata["source_atom_indices"]
                    if disorder.is_disordered(atoms[index])
                ],
                default=1.0,
            )
        else:
            continue
        assert primitive.rgba[3] == pytest.approx(expected, abs=0.005)
    assert drawn.issuperset(partial)


def _site(label, occupancy, assembly, group, x):
    return {
        "label": label,
        "elem": "C",
        "occ": occupancy,
        "da": assembly,
        "dg": group,
        "cart": [x, 0.0, 0.0],
        "frac": [x / 20.0, 0.0, 0.0],
    }


def _resolve(atoms):
    lattice = [[20.0, 0, 0], [0, 20.0, 0], [0, 0, 20.0]]
    resolution = DisorderResolution(NO_DISORDER, "", path="detector")
    return _resolve_alternatives(atoms, lattice, resolution)


def test_major_has_the_highest_occupancy_and_a_full_site_is_never_minor():
    atoms = [
        _site("C1", 0.3, "A", "1", 1.0),
        _site("C1B", 0.7, "A", "2", 1.5),
        _site("C2", 1.0, "B", "1", 8.0),
        _site("C2B", 1.0, "B", "2", 8.5),
    ]
    assert _resolve(atoms).path == "cif_part"
    assert [atom["_is_minor"] for atom in atoms] == [True, False, False, False]
    assert disorder.atom_opacity(atoms[2], {}) == 1.0


def test_an_earlier_classification_stays():
    atoms = [_site("C1", 0.3, "A", "1", 1.0), _site("C1B", 0.7, "A", "2", 1.5)]
    atoms[0]["_is_minor"], atoms[1]["_is_minor"] = False, True
    _resolve(atoms)
    assert [atom["_is_minor"] for atom in atoms] == [False, True]


def test_an_assembly_with_one_alternative_is_drawn_with_its_occupancy():
    atoms = [_site("C1", 0.4, "A", "1", 1.0)]
    assert _resolve(atoms).status == "candidates"
    assert atoms[0]["_is_minor"] is False
    assert disorder.atom_opacity(atoms[0], {}) == pytest.approx(0.4)


def test_an_untagged_partial_site_without_a_competitor_stays_opaque():
    atoms = [_site("C1", 0.5, ".", ".", 1.0)]
    assert _resolve(atoms).status == NO_DISORDER
    assert disorder.atom_opacity(atoms[0], {}) == 1.0


@pytest.mark.parametrize("resolved", [False, True])
def test_a_partial_hydrogen_without_a_parent_is_not_listed_as_a_species(resolved):
    hydrogen = {
        "label": "H1W",
        "elem": "H",
        "occ": 0.1,
        "is_disordered": True,
        "disorder_resolved": resolved,
        "_is_minor": False,
        "cart": np.zeros(3),
        "frac": np.zeros(3),
    }
    table = _fragment_table_from_atoms(
        "w", [hydrogen], None, np.eye(3),
        molcrys_analysis=SimpleNamespace(mol_indices=[[0]]),
    )
    assert table[0] == []
