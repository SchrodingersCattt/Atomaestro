"""A lone group-zero partial occupancy is not disorder to Inspect or Resolve.

Inspection, Resolve highlights and candidate generation all read disorder
membership from MolCrysKit's exclusive realizations
(``confirmed_disorder_sites``). The lone site keeps its refined occupancy,
no candidate is listed for it, and nothing is committed. A real disorder
pair (groups 1 and 2) next to it still resolves.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from mat_viewer.agent import load_structure
from mat_viewer.effects import EffectSession
from mat_viewer.operations.disorder import (
    confirmed_disorder_sites,
    resolve_disorder_with_crystals,
)
from mat_viewer.structure.inspect import inspect_payload
from mat_viewer.disorder import is_disordered as atom_is_disordered

pytestmark = [
    pytest.mark.filterwarnings("ignore::UserWarning"),
    pytest.mark.filterwarnings(
        "ignore:Setting the shape on a NumPy array has been deprecated:DeprecationWarning"
    ),
]

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
LONE = FIXTURES / "synthetic_lone_partial_occupancy.cif"
MIXED = FIXTURES / "synthetic_lone_partial_with_disorder.cif"


def _sites(crystal, symbol):
    return [site for site in crystal.get_site_records() if site.symbol == symbol]


def _raw_indices(bundle, symbol):
    return {index for index, atom in enumerate(bundle.raw_atoms) if atom.get("elem") == symbol}


def test_lone_group_zero_partial_is_not_inspected_resolved_or_committed():
    loaded = load_structure(LONE)
    bundle = loaded.frames[0].bundle
    sodium, = _sites(bundle.crystal, "Na")
    assert sodium.occupancy == pytest.approx(0.5)
    assert sodium.disorder_group in (None, 0, "0")

    assert confirmed_disorder_sites(bundle.crystal) == set()
    inspected = inspect_payload(loaded)
    assert inspected["structure"]["partial_occupancy_sites"] == 1
    assert inspected["structure"]["confirmed_disorder_sites"] == 0
    assert "Refined partial occupancy at 1 of 2 sites." in inspected["warnings"]
    assert not any("confirms disorder" in warning for warning in inspected["warnings"])

    # Same classification as the render path: the site stays opaque.
    sodium_raw, = _raw_indices(bundle, "Na")
    assert not atom_is_disordered(bundle.raw_atoms[sodium_raw])

    for method, count in (("optimal", 1), ("enumerate", 5)):
        assert resolve_disorder_with_crystals(bundle, method=method, count=count) == ([], {})

    session = EffectSession()
    ref = session.register(bundle.crystal, structure_id="lone-partial")
    response = session.preview_disorder_candidates(ref, method="optimal", count=1)
    assert response["candidates"] == []
    assert response["warnings"][-1]["category"] == "NoExclusiveSites"
    assert session.counters.commits == 0
    assert session.current_ref(ref.id).revision == ref.revision
    sodium_view, = [site for site in session.snapshot(ref).sites if site.symbol == "Na"]
    assert sodium_view.occupancy == 0.5


def test_lone_partial_beside_real_disorder_keeps_occupancy_and_is_not_highlighted():
    loaded = load_structure(MIXED)
    bundle = loaded.frames[0].bundle
    crystal = bundle.crystal
    sodium_id = str(_sites(crystal, "Na")[0].site_id)
    fluorine_ids = {str(site.site_id) for site in _sites(crystal, "F")}

    confirmed = confirmed_disorder_sites(crystal)
    assert fluorine_ids <= confirmed
    assert sodium_id not in confirmed
    structure = inspect_payload(loaded)["structure"]
    assert structure["partial_occupancy_sites"] == 3
    assert structure["confirmed_disorder_sites"] == len(confirmed)

    sodium_raw, = _raw_indices(bundle, "Na")
    fluorine_raw = _raw_indices(bundle, "F")
    assert not atom_is_disordered(bundle.raw_atoms[sodium_raw])
    assert all(atom_is_disordered(bundle.raw_atoms[index]) for index in fluorine_raw)

    for method, count in (("optimal", 1), ("enumerate", 4)):
        summaries, retained = resolve_disorder_with_crystals(bundle, method=method, count=count)
        assert summaries
        for summary in summaries:
            assert sodium_raw not in summary["highlight_indices"]
            assert summary["highlight_indices"]
            assert set(summary["highlight_indices"]) <= fluorine_raw
            replica = retained[summary["candidate_id"]]["crystal"]
            # Groups 1 and 2 still resolve to one fluorine site.
            assert len(_sites(replica, "F")) == 1
            replica_sodium, = _sites(replica, "Na")
            assert replica_sodium.occupancy == pytest.approx(0.5)

    session = EffectSession()
    ref = session.register(crystal, structure_id="lone-partial-with-disorder")
    response = session.preview_disorder_candidates(ref, method="optimal", count=1)
    candidate, = response["candidates"]
    assert sodium_id in candidate["kept_site_ids"]
    assert session.counters.commits == 0
    committed = session.commit_candidate(candidate["candidate_id"], expected_revision=1)
    sites = session.snapshot(committed.output_ref).sites
    assert [site.occupancy for site in sites if site.symbol == "Na"] == [0.5]
    assert sum(site.symbol == "F" for site in sites) == 1
    assert session.counters.commits == 1
