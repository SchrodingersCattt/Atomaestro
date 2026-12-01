"""History generation covers moves in both directions across two viewer instances."""

import json

import pytest

from mat_viewer.effects import EffectSession
from mat_viewer.effects.errors import RevisionConflict
from mat_viewer.effects.persistence import load_session, save_session
from tests.app.test_supercell_commit_focus import _backend


def test_stale_flush_cannot_revive_an_undone_structural_revision(tmp_path):
    first = _backend(tmp_path)
    try:
        scene = first.active_scene_id()
        source = first.scientific_scene_ref(scene)
        original = first.effect_session().fingerprint(source)
        commit = first.operate("build_supercell", {"a": 2, "b": 1, "c": 1}, scene_id=scene, expected_revision=1)
        current_scene = commit["scene_id"]
        first.flush_scene_store()
        other = _backend(tmp_path)
        try:
            assert other.effect_session().current_ref(source.id).revision == 2
            undone = first.undo_structure(source.id, scene_id=current_scene, expected_revision=2)
            assert undone["structure"] == source.to_dict()
            with pytest.raises(RevisionConflict):
                other.undo_structure(source.id, scene_id=current_scene, expected_revision=2)
            other._flush_effect_session()
            file = tmp_path / ".local" / "effect-session.json"
            from_disk = load_session(str(file))
            assert from_disk.current_ref(source.id) == source
            assert from_disk.fingerprint(source) == original
            assert from_disk.history_actions(source) == {"undo": False, "redo": True}
            redone = other.redo_structure(source.id, scene_id=scene, expected_revision=1)
            assert redone["structure"]["revision"] == 2
            first._flush_effect_session()
            assert load_session(str(file)).current_ref(source.id).revision == 2
        finally:
            other.close(wait=False)
    finally:
        first.close(wait=False)


def test_legacy_generation_is_seeded_from_the_saved_revision_clock(tmp_path):
    from tests.effect_builders import f1_ordered_nonorthogonal

    file = tmp_path / "session.json"
    session = EffectSession()
    ref = session.register(f1_ordered_nonorthogonal(), structure_id="sample")
    command = session.operate("build_supercell", {"a": 2, "b": 1, "c": 1}, structure_id=ref.id,
                              expected_revision=1)
    save_session(session, str(file))
    content = json.loads(file.read_text(encoding="utf-8"))
    for frame in content["structures"].values():
        del frame["history_generation"]
    file.write_text(json.dumps(content), encoding="utf-8")
    loaded = load_session(str(file))
    assert loaded.history_actions(command.output_ref) == {"undo": True, "redo": False}
    assert loaded.undo(ref.id, expected_revision=2) == ref
    with pytest.raises(RevisionConflict):
        loaded.redo(ref.id, expected_revision=2)
    assert loaded.redo(ref.id, expected_revision=1) == command.output_ref
