"""A selected molecule or disorder PART reaches the scientific panel as its member sites."""

from __future__ import annotations

import json
from pathlib import Path

from mat_viewer.app import ViewerBackend
from mat_viewer.app.backend_selection import _selection_target
from mat_viewer.app.science_views import scene_context
from mat_viewer.render.picking import atom_parent_targets

WATER = Path("benchmarks/structures/molecular_water.cif")
_KEYS = ("site_id", "molecule_index", "image")


def _backend(tmp_path: Path) -> ViewerBackend:
    local = tmp_path / ".local"
    local.mkdir(parents=True, exist_ok=True)
    (local / "catalog.local.json").write_text(
        json.dumps({"structures": {"water": {"cif_path": str(WATER.resolve()), "title": "water"}}}),
        encoding="utf-8",
    )
    return ViewerBackend(
        preset_path=str(tmp_path / "preset.json"),
        root_dir=str(tmp_path),
        names=["water"],
    )


def _largest_molecule(backend: ViewerBackend, scene_id: str):
    """The displayed molecule with the most atoms, and its atoms as click targets."""
    scene = backend.scene_for_state(backend.get_state(scene_id))
    fragments = scene.get("atom_fragment_labels") or []
    groups: dict[str, tuple[dict, list]] = {}
    for index, atom in enumerate(scene.get("draw_atoms") or []):
        fragment = fragments[index] if index < len(fragments) else None
        for parent in atom_parent_targets(atom, fragment):
            if parent["kind"] == "molecule":
                groups.setdefault(parent["id"], (parent, []))[1].append(_selection_target(atom, index))
    assert groups, "the water scene has no molecule membership"
    return max(groups.values(), key=lambda item: len(item[1]))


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
