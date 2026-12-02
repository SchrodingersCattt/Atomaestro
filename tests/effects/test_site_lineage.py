"""One template site can carry a distinct Cartesian transform on each output."""

from __future__ import annotations

import numpy as np
import pytest

from mat_viewer.effects.errors import PropertyPolicyError
from mat_viewer.effects.lineage import SiteLineage, orientations_for_unique_sources
from mat_viewer.effects.properties import apply_property_policy


_IDENTITY = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
_Z90 = ((0.0, -1.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0))


def _lineage():
    return (
        SiteLineage("out-a", "src:1:0", "site-0", (0, 0, 0), _IDENTITY),
        SiteLineage("out-b", "src:1:0", "site-0", (0, 0, 1), _Z90),
    )


def test_one_to_many_lineage_keeps_distinct_transforms():
    edges = _lineage()
    assert edges[0].source_site_id == edges[1].source_site_id
    assert edges[0].cartesian_transform != edges[1].cartesian_transform
    restored = tuple(SiteLineage.from_dict(edge.as_dict()) for edge in edges)
    assert restored[0].cartesian_transform == _IDENTITY
    assert restored[1].cartesian_transform == _Z90
    assert orientations_for_unique_sources([0, 0], edges) == {}

    produced, _dropped = apply_property_policy(
        {"forces": [[1.0, 0.0, 0.0]]},
        {"forces": {"action": "transform"}},
        command="construct_molecular_crystal",
        index_map=[0, 0],
        invalid_structure_fields=set(),
        lineage=edges,
    )
    forces = produced["site"]["forces"]
    np.testing.assert_allclose(forces[0], (1.0, 0.0, 0.0))
    np.testing.assert_allclose(forces[1], (0.0, 1.0, 0.0))


def test_copy_rejects_a_count_preserving_reorder():
    with pytest.raises(PropertyPolicyError, match="site order"):
        apply_property_policy(
            {"charges": [0.2, -0.4]},
            {"charges": {"action": "copy"}},
            command="reorder",
            index_map=[1, 0],
            invalid_structure_fields=set(),
        )


def test_copy_keeps_an_identity_site_order():
    produced, _dropped = apply_property_policy(
        {"charges": [0.2, -0.4]},
        {"charges": {"action": "copy"}},
        command="rotate_molecule",
        index_map=[0, 1],
        invalid_structure_fields=set(),
    )
    assert produced["site"]["charges"] == (0.2, -0.4)
