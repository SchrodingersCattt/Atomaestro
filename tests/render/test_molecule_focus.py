"""Display policies on a synthetic skewed molecular cell with split sites."""

from math import dist
from pathlib import Path

import pytest

from mat_viewer.agent import load_structure
from mat_viewer.molecule_focus import ContextFade, focus_plan
from mat_viewer.render import LinePrimitive

SOURCE = Path(__file__).parents[1] / "fixtures/synthetic_scope_disorder.cif"
pytestmark = pytest.mark.filterwarnings(
    "ignore:Structure contains disorder:UserWarning"
)


def load(path=SOURCE):
    return load_structure(path, frame=0).frames[0].bundle


def test_instance_expansion_and_endpoint_alpha():
    bundle = load()
    plain, info = focus_plan(bundle, [0], scope="molecule_indices", context_opacity=1)
    anchors = info["anchors"]
    seed = next(k for k, v in anchors.items() if v["molecule_index"] == 0)
    fade = ContextFade(1, 11, 0.8, 0.1)
    plan, result = focus_plan(bundle, [seed], scope="molecule", fade=fade)
    assert result["anchors"] == anchors
    points = [a["world_A"] for a in anchors.values() if a["molecule_index"] == 0]
    weights = [
        fade.alpha(min(dist(a["world_A"], p) for p in points)) for a in anchors.values()
    ]
    seen = set()
    for old, new in zip(plain.primitives, plan.primitives, strict=True):
        assert new.semantic_id == old.semantic_id
        assert new.rgba[:3] == old.rgba[:3]
        if isinstance(old, LinePrimitive):
            i, j = old.metadata["atom_indices"]
            factor = (weights[i] + weights[j]) / 2
            seen.add(factor)
            assert new.rgba[3] == pytest.approx(old.rgba[3] * factor)
        else:
            assert old.rgba == new.rgba
    assert len(seen) > 1
    for ids in ([], [seed, seed], ["stale"]):
        with pytest.raises(ValueError, match="instance IDs"):
            focus_plan(bundle, ids, scope="molecule")


def test_smooth_bounds():
    fade = ContextFade(2, 6, 1, 0)
    assert [fade.alpha(x) for x in (0, 2, 3, 4, 6, 10)] == [1, 1, 0.84375, 0.5, 0, 0]
    for args in [(1, 1, 1, 0), (0, float("inf"), 1, 0), (0, 1, 0, 1)]:
        with pytest.raises(ValueError):
            ContextFade(*args)
