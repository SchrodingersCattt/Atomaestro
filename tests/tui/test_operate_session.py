"""Successive terminal operations accumulate one scientific revision chain."""

from __future__ import annotations

from pathlib import Path
import json
from types import SimpleNamespace

from mat_viewer.structure.cif_parse import load_cif
from mat_viewer.tui.operate_command import execute_operate_command

CIF = Path("docs/qa/urea-default.cif")


def test_second_operate_command_does_not_reload_the_original_cif(monkeypatch):
    original = load_cif
    poisoned = {"on": False}

    def counted(path, *args, **kwargs):
        loaded = original(path, *args, **kwargs)
        if poisoned["on"]:
            loaded.crystal.metadata["reloaded"] = True
        return loaded

    monkeypatch.setattr("mat_viewer.structure.cif_parse.load_cif", counted)
    crystal = SimpleNamespace(source_path=str(CIF.resolve()), title="urea")
    _message, first = execute_operate_command(crystal, ["build-supercell", "2", "1", "1"])
    session = first._effect_session
    sites = session.snapshot(session.current_ref("urea")).n_sites
    poisoned["on"] = True
    _message, second = execute_operate_command(first, ["build-supercell", "2", "1", "1"])
    assert second._effect_session is session
    assert session.current_ref("urea").revision == 3
    assert session.snapshot(session.current_ref("urea")).n_sites == sites * 2
    assert "reloaded" not in session.checkout(session.current_ref("urea")).metadata


def test_science_uses_the_displayed_trajectory_frame_after_the_source_moves(tmp_path):
    from mat_viewer.tui.loader_adapter import load_for_tui
    from mat_viewer.tui.science_command import science_command

    path = tmp_path / "two-frames.extxyz"
    path.write_text('1\nLattice="8 0 0 0 8 0 0 0 8" pbc="T T T"\nHe 1 2 3\n'
                    '2\nLattice="9 0 0 0 9 0 0 0 9" pbc="T T T"\nHe 1 2 3\nNe 5 6 7\n',
                    encoding="utf-8")
    ir = load_for_tui(str(path), frame=1)
    path.rename(tmp_path / "moved.extxyz")
    payload = json.loads(science_command(SimpleNamespace(crystal=ir), ["composition"]))
    assert payload["data"]["species_counts"] == {"He": 1, "Ne": 1}
    assert payload["data"]["lattice"]["a"] == 9.0


def test_standalone_construction_skips_the_active_terminal_structure(tmp_path):
    from zipfile import ZipFile
    from mat_viewer.tui.science_command import science_command

    controller = SimpleNamespace(crystal=SimpleNamespace(source_path=None))
    recipe = Path(__file__).resolve().parents[1] / "fixtures/scientific_chain_winding.json"
    target = tmp_path / "chain.zip"
    science_command(controller, ["build_periodic_chains", "--params-file", str(recipe), "-o", str(target)])
    with ZipFile(target) as archive:
        assert json.loads(archive.read("manifest.json"))["inputs"] == []
