"""Registry, public MolCrysKit symbols, and the 0.9.0 compensation record."""

from __future__ import annotations

import ast
from pathlib import Path

from mat_viewer.mck_compat.registry import PIN, WORKAROUNDS
from mat_viewer.workbench.registry import capabilities


ROOT = Path(__file__).resolve().parents[2]


def test_capability_names_are_unique_and_public_symbols_resolve():
    specs = capabilities()
    assert len(specs) == len(set(specs))
    missing = {name: spec.missing() for name, spec in specs.items() if spec.missing()}
    assert not missing


def test_mck_compat_records_the_pin_and_a_removal_condition():
    assert PIN == "0.9.0"
    assert [item.id for item in WORKAROUNDS] == [
        "supercell-bond-records",
        "cli-periodic-chain-request",
        "reorient-bond-records",
        "graph-node-symbols",
        "unique-symbol-isomorphism",
        "cif-parallel-images",
    ]
    for item in WORKAROUNDS:
        assert item.applies_to == "molcrys-kit==0.9.0"
        assert item.removal.startswith("Delete when")
        assert "No numbered upstream issue is recorded in Atomaestro." in item.upstream


def test_disorder_panels_do_not_import_each_other():
    app = ROOT / "mat_viewer" / "app"

    def module_imports(name):
        tree = ast.parse((app / name).read_text(encoding="utf-8"))
        found = []
        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                found.append(ast.dump(node))
        return "\n".join(found)

    candidates = module_imports("callbacks_candidates.py")
    disorder = module_imports("callbacks_disorder.py")
    assert "callbacks_disorder" not in candidates
    assert "callbacks_candidates" not in disorder


def test_science_page_splits_jobs_revisions_and_projection():
    assets = ROOT / "frontend" / "assets"
    controller = (assets / "science_workbench.js").read_text(encoding="utf-8")
    assert "window.AtomaestroScienceJobs" in (assets / "science_jobs.js").read_text(encoding="utf-8")
    assert "window.AtomaestroScienceRevision" in (assets / "science_revision.js").read_text(encoding="utf-8")
    assert "window.AtomaestroScienceStore" in (assets / "science_store.js").read_text(encoding="utf-8")
    assert "AtomaestroScienceJobs" in controller
    assert "AtomaestroScienceRevision" in controller
    assert "function fetchOk" not in controller
    assert "function poll" not in controller
    assert "ensemble_artifact_id" in (assets / "science_results.js").read_text(encoding="utf-8")
