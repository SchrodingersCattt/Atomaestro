from __future__ import annotations

import argparse
from pathlib import Path

import pytest

from mat_viewer.cli import _build_render_parser
from mat_viewer.loader import build_loaded_crystal
from mat_viewer.render.cli_controls import bond_thresholds_from_args


def test_issue_58_renderer_cli_exposes_pair_cutoffs() -> None:
    """Keep the caller-facing renderer policy contract from regressing."""

    parser = argparse.ArgumentParser()
    render = _build_render_parser(parser.add_subparsers())
    args = render.parse_args(
        [
            "structure.cif",
            "-o",
            "figure.png",
            "--bond-scale",
            "1.05",
            "--bond-threshold",
            "Zn,N=2.5",
        ]
    )
    assert args.bond_scale == 1.05
    assert bond_thresholds_from_args(args) == {("N", "Zn"): 2.5}


WATER = Path(__file__).resolve().parents[1] / "benchmarks/structures/molecular_water.cif"


def _assert_bonds(source, expected, *, pieces=1, **policy):
    from mat_viewer.agent import load_structure, prepare_render

    loaded = load_structure(source, **policy)
    bundle = loaded.frames[0].bundle
    assert bundle.molcrys_analysis.bond_pairs == expected
    plan = prepare_render(
        loaded,
        render_spec={"representation": "ball_stick", "show_cell": False},
    )
    # A two-colour O-H bond has one half-cylinder per element.
    assert [
        tuple(primitive.metadata["atom_indices"])
        for primitive in plan.primitives
        if primitive.metadata.get("kind") == "bond"
    ] == [pair for pair in expected for _ in range(pieces)]
    return bundle


def test_default_water_has_only_two_oxygen_hydrogen_bonds():
    _assert_bonds(WATER, [(0, 1), (0, 2)], pieces=2)


def test_hydrogen_molecule_still_has_a_bond(tmp_path):
    # Reuse the P1 cell with a separate 0.742 Å hydrogen molecule.
    hydrogen = tmp_path / "hydrogen.cif"
    header = WATER.read_text(encoding="utf-8").split("O1 O", 1)[0]
    hydrogen.write_text(
        header + "H1 H 0.50000 0.5 0.5 1\nH2 H 0.59275 0.5 0.5 1\n", encoding="utf-8"
    )
    _assert_bonds(hydrogen, [(0, 1)])
    _assert_bonds(hydrogen, [(0, 1)], bond_thresholds={("H", "O"): 0.1})


def test_public_loader_and_renderer_use_pair_cutoff_policy() -> None:
    """A strict O-H cutoff removes both bonds from the public render plan."""
    bundle = _assert_bonds(WATER, [], bond_thresholds={("H", "O"): 0.1})
    assert bundle.bond_thresholds == {("H", "O"): 0.1}


def test_batch_renderer_rejects_bond_threshold_instead_of_dropping_it() -> None:
    """Batch/auto dispatch must never silently ignore a chemistry option."""
    from mat_viewer.cli import _build_render_parser
    from mat_viewer.render.fast_cli import render_batch_if_selected

    parser = argparse.ArgumentParser()
    render = _build_render_parser(parser.add_subparsers())
    args = render.parse_args(
        [
            "structure.xyz",
            "-o",
            "figure.png",
            "--renderer",
            "batch",
            "--style",
            "ball",
            "--bond-threshold",
            "C,C=1.5",
        ]
    )
    with pytest.raises(ValueError, match=r"--bond-threshold"):
        render_batch_if_selected(args, install_command="")


def test_rest_policy_reload_rebuilds_direct_and_uploaded_bundles(
    monkeypatch, tmp_path
) -> None:
    """Reloading config must replace the cached MolCrysKit bond graph."""
    from types import SimpleNamespace

    from mat_viewer.app import backend_core
    from mat_viewer.app.backend import ViewerBackend

    backend = ViewerBackend(
        preset_path=str(tmp_path / "preset.json"),
        root_dir=str(tmp_path),
    )
    try:
        direct = build_loaded_crystal(
            name="direct-water",
            cif_path="benchmarks/structures/molecular_water.cif",
            source="direct",
        )
        uploaded = build_loaded_crystal(
            name="uploaded-water",
            cif_path="benchmarks/structures/molecular_water.cif",
            source="upload",
        )
        backend.bundles[direct.name] = direct
        backend.bundles[uploaded.name] = uploaded
        assert direct.molcrys_analysis.bond_pairs == [(0, 1), (0, 2)]
        assert uploaded.molcrys_analysis.bond_pairs == [(0, 1), (0, 2)]

        monkeypatch.setattr(
            backend_core,
            "current_config",
            lambda: SimpleNamespace(
                mck_overrides={
                    "bond_scale": 1.0,
                    "bond_thresholds": [
                        {"elements": ["H", "O"], "cutoff": 0.1}
                    ],
                }
            ),
        )
        backend.reload_bond_policy()

        # The existing bundle objects are updated in place, so any active
        # scene reference observes the new policy immediately.
        assert backend.bundles[direct.name] is direct
        assert backend.bundles[uploaded.name] is uploaded
        assert direct.molcrys_analysis.bond_pairs == []
        assert uploaded.molcrys_analysis.bond_pairs == []
    finally:
        backend.close(wait=False)
