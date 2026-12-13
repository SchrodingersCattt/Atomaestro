"""Legacy candidate cutoffs must not hide a radius-lookup failure."""

from __future__ import annotations

import pytest

from mat_viewer.structure.bonds import _MAX_CANDIDATE_CUTOFF, _effective_cutoff
from mat_viewer.style.palette import cov_r


def test_candidate_cutoff_uses_covalent_radii():
    atoms = [{"elem": "C"}, {"elem": "O"}]
    radii = sorted((cov_r("C"), cov_r("O")), reverse=True)
    expected = min(radii[0] + radii[1] + 0.42, _MAX_CANDIDATE_CUTOFF)

    cutoff = _effective_cutoff(atoms)

    assert cutoff == pytest.approx(expected)
    assert cutoff < _MAX_CANDIDATE_CUTOFF


def test_unknown_element_uses_the_tabulated_default():
    cutoff = _effective_cutoff([{"elem": "C"}, {"elem": "qq"}])

    assert cutoff < _MAX_CANDIDATE_CUTOFF


def test_radius_lookup_failure_is_not_replaced_by_the_guard(monkeypatch):
    def fail(element):
        raise RuntimeError(f"radius table failed for {element}")

    monkeypatch.setattr("mat_viewer.structure.bonds.cov_r", fail)

    with pytest.raises(RuntimeError, match="radius table failed for C"):
        _effective_cutoff([{"elem": "C"}])
