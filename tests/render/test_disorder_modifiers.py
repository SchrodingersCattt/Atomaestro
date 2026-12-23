from __future__ import annotations

from mat_viewer.disorder import atom_opacity


def test_disorder_opacity_is_independent_from_minor_identity():
    assert atom_opacity({"is_minor": True}, {"disorder": "opacity", "minor_opacity": 0.25}) == 0.25
    assert atom_opacity({"is_minor": True}, {"disorder": "outline_rings", "minor_opacity": 0.25}) == 1.0
    assert atom_opacity({}, {"disorder": "none", "major_opacity": 0.8}) == 0.8
