"""Ordered DAP-4 structures keep every ammonium ion whole.

Oracle: the refined CIF lists (H2dabco)(NH4)(ClO4)3 with Z = 8. Each NH4+
nitrogen sits on an inversion centre with eight H sites of occupancy 1/2, so
any ordered cell holds 8 C6H14N2, 8 NH4 and 24 ClO4.
"""

from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

from mat_viewer.effects import EffectSession
from mat_viewer.effects.errors import OperationRejected
from mat_viewer.operations import disorder_ensemble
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
    crystal.disorder_provenance = SimpleNamespace(
        composition_findings=tuple({"check": "hydrogen", "cause": cause} for cause in causes)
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
