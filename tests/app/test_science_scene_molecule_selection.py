"""A selected molecule or disorder PART reaches the scientific panel as its member sites."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from mat_viewer.app import ViewerBackend
from mat_viewer.app.backend_selection import _selection_target
from mat_viewer.app.science_views import scene_context, site_targets
from mat_viewer.effects.errors import RevisionConflict, ValidationError
from mat_viewer.render.picking import atom_parent_targets

WATER = Path("benchmarks/structures/molecular_water.cif")
CATION = Path("tests/fixtures/synthetic_disordered_cation.cif")
DAP4 = Path("scripts/data/DAP-4.cif")
WRAPPED = Path("tests/fixtures/scientific_wrapped_water.cif")
CAF2 = Path("tests/fixtures/cod_1000043.cif")
_KEYS = ("site_id", "molecule_index", "image")


def _backend(tmp_path: Path, cif: Path = WATER, name: str = "water") -> ViewerBackend:
    local = tmp_path / ".local"
    local.mkdir(parents=True, exist_ok=True)
    (local / "catalog.local.json").write_text(
        json.dumps({"structures": {name: {"cif_path": str(cif.resolve()), "title": name}}}),
        encoding="utf-8",
    )
    return ViewerBackend(
        preset_path=str(tmp_path / "preset.json"),
        root_dir=str(tmp_path),
        names=[name],
    )


def _parents(backend: ViewerBackend, scene_id: str, kind: str):
    """Displayed parents of ``kind`` with their member atoms as click targets."""
    scene = backend.scene_for_state(backend.get_state(scene_id))
    fragments = scene.get("atom_fragment_labels") or []
    groups: dict[str, tuple[dict, list, list]] = {}
    for index, atom in enumerate(scene.get("draw_atoms") or []):
        fragment = fragments[index] if index < len(fragments) else None
        for parent in atom_parent_targets(atom, fragment):
            if parent["kind"] == kind:
                entry = groups.setdefault(parent["id"], (parent, [], []))
                entry[1].append(_selection_target(atom, index))
                entry[2].append(atom)
    return list(groups.values())


def _largest_molecule(backend: ViewerBackend, scene_id: str):
    """The displayed molecule with the most atoms, and its atoms as click targets."""
    groups = _parents(backend, scene_id, "molecule")
    assert groups, "the scene has no molecule membership"
    parent, members, _atoms = max(groups, key=lambda item: len(item[1]))
    return parent, members


def _select(backend: ViewerBackend, scene_id: str, targets: list[dict]) -> list[dict]:
    backend.patch_state({"selection": {"targets": targets}}, scene_id=scene_id, broadcast=False)
    return scene_context(backend, scene_id)["selected"]


def _rows(selected: list[dict]) -> list[dict]:
    return [{key: row[key] for key in _KEYS} for row in selected]


def test_selected_molecule_lists_every_member_site(tmp_path: Path):
    backend = _backend(tmp_path)
    try:
        scene_id = backend.active_scene_id()
        molecule, members = _largest_molecule(backend, scene_id)
        assert len(members) >= 3  # O and two H

        by_molecule = _select(backend, scene_id, [molecule])
        by_atoms = _select(backend, scene_id, members)

        assert len(by_molecule) == len(members)
        assert _rows(by_molecule) == _rows(by_atoms)
        assert {row["parent_id"] for row in by_molecule} == {molecule["id"]}
        assert len({row["molecule_index"] for row in by_molecule}) == 1
        assert all("parent_id" not in row for row in by_atoms)
        assert len({(row["site_id"], tuple(row["image"])) for row in by_molecule}) == len(members)
    finally:
        backend.close()


def test_molecule_and_its_atom_are_listed_once(tmp_path: Path):
    backend = _backend(tmp_path)
    try:
        scene_id = backend.active_scene_id()
        molecule, members = _largest_molecule(backend, scene_id)

        selected = _select(backend, scene_id, [members[0], molecule])

        assert len(selected) == len(members)
        assert "parent_id" not in selected[0]
        assert _rows(selected[:1]) == _rows(_select(backend, scene_id, [members[0]]))
    finally:
        backend.close()


def test_unknown_molecule_contributes_no_sites(tmp_path: Path):
    backend = _backend(tmp_path)
    try:
        scene_id = backend.active_scene_id()
        selected = _select(backend, scene_id, [{"kind": "molecule", "id": "molecule:999999"}])
        assert selected == []
    finally:
        backend.close()


def test_hidden_hydrogens_stay_in_the_selected_molecule(tmp_path: Path):
    """Display visibility does not decide which sites a molecule is made of."""
    backend = _backend(tmp_path)
    try:
        scene_id = backend.active_scene_id()
        assert "hydrogens" in (backend.get_state(scene_id).get("display_options") or [])
        molecule, members = _largest_molecule(backend, scene_id)
        shown = _select(backend, scene_id, [molecule])
        options = [item for item in backend.get_state(scene_id)["display_options"] if item != "hydrogens"]
        backend.patch_state({"display_options": options}, scene_id=scene_id, broadcast=False)
        drawn = backend.scene_for_state(backend.get_state(scene_id))["draw_atoms"]
        assert not any(str(atom.get("elem")) == "H" for atom in drawn)

        hidden = _select(backend, scene_id, [molecule])

        assert len(shown) == len(members) >= 3
        assert _rows(hidden) == _rows(shown)
    finally:
        backend.close()


@pytest.mark.filterwarnings("ignore:Structure contains disorder:UserWarning")
def test_selected_disorder_part_lists_only_that_part(tmp_path: Path):
    backend = _backend(tmp_path, CATION, "cation")
    try:
        scene_id = backend.active_scene_id()
        parts = _parents(backend, scene_id, "part")
        assert len(parts) >= 2, "the disordered cation fixture has two PARTs"
        rows_by_part = {}
        for part, members, _atoms in parts:
            selected = _select(backend, scene_id, [part])
            assert _rows(selected) == _rows(_select(backend, scene_id, members))
            assert {row["parent_id"] for row in selected} == {part["id"]}
            assert len(selected) == len(members)
            rows_by_part[part["id"]] = {row["site_id"] for row in selected}
        first, second = list(rows_by_part.values())[:2]
        assert first.isdisjoint(second)
        molecule = next(item for item in atom_parent_targets(parts[0][2][0]) if item["kind"] == "molecule")
        whole = {row["site_id"] for row in _select(backend, scene_id, [molecule])}
        assert first | second <= whole
    finally:
        backend.close()


def _images(members) -> list[tuple]:
    return [tuple(member.get("image_shift") or (0, 0, 0)) for member in members]


def test_periodic_molecule_copies_keep_their_images(tmp_path: Path):
    """A molecule drawn at another periodic image reaches the panel at that image."""
    backend = _backend(tmp_path, DAP4, "DAP-4")
    try:
        scene_id = backend.active_scene_id()
        backend.patch_state({"display_mode": "unit_cell"}, scene_id=scene_id, broadcast=False)
        molecules = [(parent, members) for parent, members, _atoms in _parents(backend, scene_id, "molecule")]
        shifted = [item for item in molecules if any(image != (0, 0, 0) for image in _images(item[1]))]
        assert shifted, "DAP-4 in unit-cell scope draws molecules at non-zero periodic images"
        # Prefer a copy whose members sit at different images (drawn across a face).
        shifted.sort(key=lambda item: -len(set(_images(item[1]))))
        parent, members = shifted[0]

        selected = _select(backend, scene_id, [parent])

        assert _rows(selected) == _rows(_select(backend, scene_id, members))
        assert sorted(tuple(row["image"]) for row in selected) == sorted(_images(members))
        assert any(tuple(row["image"]) != (0, 0, 0) for row in selected)
        assert len({row["molecule_index"] for row in selected}) == 1
    finally:
        backend.close()


@pytest.mark.filterwarnings("ignore:Structure contains disorder:UserWarning")
@pytest.mark.parametrize("cif,mode,repeat", [
    (DAP4, "formula_unit", False), (DAP4, "formula_unit", True), (WRAPPED, "unit_cell", False),
    (CAF2, "formula_unit", False), (CAF2, "unit_cell", False),
])
def test_selected_molecule_images_reproduce_drawn_positions(tmp_path: Path, cif, mode, repeat):
    """Source site position plus the listed image is where the member is drawn."""
    backend = _backend(tmp_path, cif, "case")
    try:
        scene_id = backend.active_scene_id()
        transforms = [{"kind": "repeat", "params": {"a": 2}}] if repeat else []
        backend.patch_state({"display_mode": mode, "transforms": transforms}, scene_id=scene_id, broadcast=False)
        snap = backend.effect_session().snapshot(backend.scientific_scene_ref(scene_id))
        sites = {site.site_id: site for site in snap.sites}
        matrix = np.asarray(backend.scene_for_state(backend.get_state(scene_id))["M"], dtype=float)
        for parent, members, atoms in _parents(backend, scene_id, "molecule"):
            for targets in ([parent], members):  # double-click and atom by atom
                selected = _select(backend, scene_id, targets)
                assert len(selected) == len(atoms)
                for row in selected:
                    position = np.asarray(sites[row["site_id"]].cartesian) + np.asarray(row["image"]) @ matrix
                    assert min(np.linalg.norm(position - atom["cart"]) for atom in atoms) < 1e-6
    finally:
        backend.close()


def test_report_sites_map_to_drawn_atoms_without_editing(tmp_path: Path):
    backend = _backend(tmp_path)
    try:
        scene_id = backend.active_scene_id()
        before = scene_context(backend, scene_id)
        ids = [site["site_id"] for site in before["sites"]][:3]

        found = site_targets(backend, scene_id, ids, before["fingerprint"])

        assert found["missing_site_ids"] == []
        assert {row["site_id"] for row in _select(backend, scene_id, found["targets"])} == set(ids)
        options = [item for item in backend.get_state(scene_id)["display_options"] if item != "hydrogens"]
        backend.patch_state({"display_options": options}, scene_id=scene_id, broadcast=False)
        hidden = site_targets(backend, scene_id, ids, before["fingerprint"])
        assert hidden["missing_site_ids"]
        assert len(hidden["targets"]) < len(found["targets"])
        assert scene_context(backend, scene_id)["ref"] == before["ref"]
        with pytest.raises(RevisionConflict):
            site_targets(backend, scene_id, ids, "stale")
        with pytest.raises(ValidationError):
            site_targets(backend, scene_id, ["absent"], before["fingerprint"])
    finally:
        backend.close()
