import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from effect_builders import f1_ordered_nonorthogonal
from mat_viewer.effects import EffectSession
from mat_viewer.effects.errors import RevisionConflict, ValidationError
from mat_viewer.workbench.artifacts import Artifacts
from mat_viewer.workbench.service import ScientificWorkbench


def test_analysis_archive_is_immutable_reproducible_and_independent_of_scenes(tmp_path):
    session = EffectSession()
    ref = session.register(f1_ordered_nonorthogonal(), structure_id="sample")
    board = ScientificWorkbench(session, tmp_path)
    report = board.run("composition", ref)
    assert report["data"]["n_sites"] == session.snapshot(ref).n_sites
    assert report == board.run("composition", ref)
    assert report == Artifacts(tmp_path).read(report["artifact_id"])
    with ZipFile(board.artifacts.path(report["artifact_id"])) as archive:
        assert json.loads(archive.read("manifest.json")) == report
    assert session.current_ref("sample") == ref
    with pytest.raises(ValueError):
        board.run("composition", ref, {"unknown": True})
    with pytest.raises(ValidationError):
        board.preview(report["artifact_id"], 0)
    session.operate("build_supercell", {"a": 2, "b": 1, "c": 1}, structure_id="sample", expected_revision=1)
    with pytest.raises(RevisionConflict):
        board.run("composition", ref)
    assert board.artifacts.read(report["artifact_id"]) == report


@pytest.mark.parametrize("name", ["../escape", "/external", "manifest.json", "C:/external"])
def test_invalid_companion_is_refused_before_publication(tmp_path, name):
    with pytest.raises(ValidationError):
        Artifacts(tmp_path).put({}, {name: b"x"})
    assert not list(Path(tmp_path).iterdir())
