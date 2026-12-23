"""Atom-label conformance matrix (see label_conformance.py)."""

from __future__ import annotations

import pytest

from mat_viewer.render.overlay.labels import label_layout

from tests.conformance import label_conformance as lc
from tests.conformance.measure import NotMeasurable


def _params():
    return [
        pytest.param(backend.backend_id, check, id=f"{backend.backend_id}-{check}",
                     marks=lc.marks_for(backend.backend_id, check))
        for backend in lc.LABEL_BACKENDS
        for check in lc.CHECKS
    ]


@pytest.mark.parametrize(("backend_id", "check"), _params())
def test_labels_follow_the_shared_layout(backend_id, check):
    try:
        observation = lc.observe(backend_id)
    except NotMeasurable as exc:
        pytest.fail(f"{backend_id}: {exc}")
    plan = lc.label_scene()
    {"shown": lc.check_shown, "position": lc.check_position}[check](observation, plan)


def test_the_scene_hides_exactly_the_covered_atom():
    layout = label_layout(lc.label_scene())
    assert [text for _atom, text, _reason in layout.hidden] == ["Hidden"]
    assert layout.n_placed == 6 and layout.n_dropped == 0


def test_every_ledger_entry_names_a_backend_and_is_used():
    ids = set(lc.LABEL_BACKENDS_BY_ID)
    for entry in lc.LABEL_LEDGER:
        assert entry.backend in ids and entry.reason.strip()
        assert any(entry.covers(entry.backend, "scene", check) for check in lc.CHECKS)
    keys = [(e.backend, e.check) for e in lc.LABEL_LEDGER]
    assert len(keys) == len(set(keys))
