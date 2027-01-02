"""Ordered DAP-4 structures keep every ammonium ion whole.

Oracle: the refined CIF lists (H2dabco)(NH4)(ClO4)3 with Z = 8. Each NH4+
nitrogen sits on an inversion centre with eight H sites of occupancy 1/2, so
any ordered cell holds 8 C6H14N2, 8 NH4 and 24 ClO4.
"""

from base64 import b64encode
from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest

from mat_viewer.app.backend import ViewerBackend
from mat_viewer.effects import EffectSession
from mat_viewer.effects.errors import OperationRejected, ValidationError
from mat_viewer.operations import disorder as resolver, disorder_ensemble
from mat_viewer.operations.disorder_ensemble import disorder_request, generate_realizations
from mat_viewer.workbench.service import import_file

DAP4 = Path(__file__).resolve().parents[2] / "scripts" / "data" / "DAP-4-user-disorder.cif"

pytestmark = [
    pytest.mark.filterwarnings("ignore:Structure contains disorder:UserWarning"),
    pytest.mark.filterwarnings(
        "ignore:Setting the shape on a NumPy array has been deprecated:DeprecationWarning"
    ),
]


def _composition(crystal):
    return Counter(
        tuple(sorted(Counter(molecule.get_chemical_symbols()).items()))
        for molecule in crystal.molecules
    )


@pytest.fixture(scope="module")
def dap4():
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        session = EffectSession()
        ref = import_file(session, DAP4)
        snapshot = session.snapshot(ref)
        return session._resolve(ref).crystal, snapshot


@pytest.mark.parametrize("independent", [False, True])
@pytest.mark.parametrize("method", ["optimal", "enumerate", "random"])
def test_dap4_realizations_keep_every_ammonium_whole(dap4, method, independent):
    source, snapshot = dap4
    request = disorder_request(method, 2, 1 if method == "random" else None, False, independent)
    realizations, _warnings = generate_realizations(source, snapshot, request)
    assert realizations
    for realization in realizations:
        assert _composition(realization.crystal) == {
            (("C", 6), ("H", 14), ("N", 2)): 8,
            (("H", 4), ("N", 1)): 8,
            (("Cl", 1), ("O", 4)): 24,
        }


def _with_findings(crystal, *causes):
    crystal.disorder_provenance = replace(
        crystal.disorder_provenance,
        composition_findings=tuple({"check": "hydrogen", "cause": cause} for cause in causes),
    )
    return crystal


def _replicas_with(monkeypatch, *cause_sets):
    original = disorder_ensemble.generate_ordered_replicas_from_disordered_sites

    def generate(**kwargs):
        replicas = original(**kwargs)
        assert len(replicas) == len(cause_sets)
        return [
            (_with_findings(crystal, *causes), kept)
            for (crystal, kept), causes in zip(replicas, cause_sets)
        ]

    monkeypatch.setattr(
        disorder_ensemble, "generate_ordered_replicas_from_disordered_sites", generate
    )


def test_an_incomplete_realization_is_refused(dap4, monkeypatch):
    source, snapshot = dap4
    request = disorder_request("enumerate", 2, None, False, False)
    _replicas_with(monkeypatch, ("resolver",), ("resolver",))
    with pytest.raises(OperationRejected, match="incomplete ordered structure: check=hydrogen"):
        generate_realizations(source, snapshot, request)


def test_only_the_faulty_realization_is_left_out(dap4, monkeypatch):
    source, snapshot = dap4
    request = disorder_request("enumerate", 2, None, False, False)
    _replicas_with(monkeypatch, ("resolver",), ("input_disagreement",))
    realizations, warnings = generate_realizations(source, snapshot, request)
    assert len(realizations) == 1
    assert [w["category"] for w in warnings].count("IncompleteRealization") == 1


@pytest.fixture
def viewer(tmp_path):
    backend = ViewerBackend(preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path))
    contents = "data:text/plain;base64," + b64encode(DAP4.read_bytes()).decode()
    bundle = backend.add_uploaded_bundle(contents, DAP4.name)
    yield backend, backend.create_scene(label="dap4", structure=bundle.name)["id"]
    backend.close()


def _resolve_in_viewer(viewer, monkeypatch, *causes):
    original = resolver._call_mck_replicas

    def call(*args, **kwargs):
        batch = original(*args, **kwargs)
        # The resolver caches its crystals, so mark copies.
        marked = [(_with_findings(crystal.copy(), *causes), kept) for crystal, kept in batch.replicas]
        return replace(batch, replicas=marked)

    monkeypatch.setattr(resolver, "_call_mck_replicas", call)
    backend, scene = viewer
    rows = backend.resolve_disorder(scene, method="enumerate", count=1)

    def commit(**options):
        return backend.operate(
            "commit_disorder_candidate",
            {"candidate_id": rows[0]["candidate_id"]},
            scene_id=scene,
            **options,
        )

    return rows, commit


def test_the_viewer_cannot_commit_a_retained_incomplete_candidate(viewer, monkeypatch):
    rows, commit = _resolve_in_viewer(viewer, monkeypatch, "resolver")
    assert rows[0]["incomplete"] == "check=hydrogen"
    assert "IncompleteRealization" in {w["category"] for w in rows.resolution.warnings}
    for preview in (True, False):
        with pytest.raises(ValidationError, match="incomplete ordered structure: check=hydrogen"):
            commit(preview=preview)


def test_the_viewer_commits_a_retained_complete_candidate(viewer, monkeypatch):
    rows, commit = _resolve_in_viewer(viewer, monkeypatch, "input_disagreement")
    assert "incomplete" not in rows[0]
    assert commit()["status"] == "committed"
