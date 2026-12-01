"""History generation covers moves in both directions across two viewer instances."""

import json
import multiprocessing
from pathlib import Path

import pytest

from mat_viewer.effects import EffectSession
from mat_viewer.effects.errors import RevisionConflict
from mat_viewer.effects.persistence import load_session, save_session
from tests.app.test_supercell_commit_focus import _backend


def _stale_process(root, source_id, pipe):
    other = _backend(Path(root))
    try:
        session = other.effect_session()
        def local_scene(ref):
            name = session.viewer_name(ref)
            entry = next((s for s in other.scene_options() if s["structure_name"] == name), None)
            return (entry or other.create_scene(structure=name, label=name))["id"]
        current = session.current_ref(source_id)
        committed_scene = local_scene(current)
        source_scene = local_scene(session.revisions(source_id)[0])
        pipe.send(current.revision)
        if not pipe.poll(60) or pipe.recv() != "undo persisted":
            return
        try:
            other.undo_structure(source_id, scene_id=committed_scene, expected_revision=2)
        except RevisionConflict:
            stale_conflict = True
        else:
            stale_conflict = False
        other._flush_effect_session()
        pipe.send(stale_conflict)
        if not pipe.poll(60) or pipe.recv() != "redo":
            return
        redone = other.redo_structure(source_id, scene_id=source_scene, expected_revision=1)
        pipe.send(redone["structure"])
    except Exception as exc:
        pipe.send({"error": f"{type(exc).__name__}: {exc}"})
        raise
    finally:
        other.close(wait=False)
        pipe.close()


@pytest.mark.timeout(120)
def test_stale_process_cannot_revive_an_undone_structural_revision(tmp_path):
    first = _backend(tmp_path)
    try:
        scene = first.active_scene_id()
        source = first.scientific_scene_ref(scene)
        original = first.effect_session().fingerprint(source)
        commit = first.operate("build_supercell", {"a": 2, "b": 1, "c": 1}, scene_id=scene, expected_revision=1)
        current_scene = commit["scene_id"]
        first.flush_scene_store()
        ctx = multiprocessing.get_context("spawn")
        parent, child = ctx.Pipe()
        process = ctx.Process(target=_stale_process, args=(str(tmp_path), source.id, child))
        process.start()
        child.close()
        try:
            assert parent.poll(45) and parent.recv() == 2
            undone = first.undo_structure(source.id, scene_id=current_scene, expected_revision=2)
            assert undone["structure"] == source.to_dict()
            parent.send("undo persisted")
            assert parent.poll(30) and parent.recv() is True
            file = tmp_path / ".local" / "effect-session.json"
            from_disk = load_session(str(file))
            assert from_disk.current_ref(source.id) == source
            assert from_disk.fingerprint(source) == original
            assert from_disk.history_actions(source) == {"undo": False, "redo": True}
            parent.send("redo")
            assert parent.poll(30) and parent.recv()["revision"] == 2
            process.join(30)
            assert process.exitcode == 0
            first._flush_effect_session()
            assert load_session(str(file)).current_ref(source.id).revision == 2
        finally:
            parent.close()
            if process.is_alive():
                process.terminate()
                process.join(10)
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


def test_failed_replacement_leaves_the_original_redo_branch_reachable(tmp_path, monkeypatch):
    backend = _backend(tmp_path)
    try:
        scene = backend.active_scene_id()
        ref = backend.scientific_scene_ref(scene)
        first = backend.operate("build_supercell", {"a": 2, "b": 1, "c": 1}, scene_id=scene, expected_revision=1)
        previous = backend.effect_session().current_ref(ref.id)
        backend.undo_structure(ref.id, scene_id=first["scene_id"], expected_revision=2)
        def failed_install(*args, **kwargs):
            raise RuntimeError("publication failed")
        monkeypatch.setattr(backend, "_install_published_bundle", failed_install)
        with pytest.raises(RuntimeError, match="publication failed"):
            backend.operate("build_supercell", {"a": 3, "b": 1, "c": 1}, scene_id=scene, expected_revision=1)
        assert backend.effect_session().current_ref(ref.id) == ref
        assert backend.redo_structure(ref.id, scene_id=scene, expected_revision=1)["structure"] == previous.to_dict()
    finally:
        backend.close(wait=False)
