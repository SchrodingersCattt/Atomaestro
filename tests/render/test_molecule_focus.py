"""Display policies on a synthetic skewed molecular cell with split sites."""

from math import dist
from pathlib import Path

import pytest

from mat_viewer.agent import load_structure
from mat_viewer.display.molecule_focus import ContextFade, focus_plan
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


def comparison(tmp_path):
    # Translate C and turn the C-O vector from lattice a to b.
    right = tmp_path / "turned.cif"
    right.write_text(
        SOURCE.read_text()
        .replace("0.42 0.40 0.35", "0.33 0.54 0.35")
        .replace("0.30 0.40 0.35", "0.33 0.42 0.35")
    )
    bundles = (load(), load(right))
    revisions = [
        focus_plan(b, [0], scope="molecule_indices")[1]["structure_fingerprint"]
        for b in bundles
    ]
    assert revisions[0] != revisions[1]
    pairs = [
        ["atom:source:0|disorder:0", "atom:source:0|disorder:0"],
        ["atom:source:4|disorder:0", "atom:source:4|disorder:0"],
    ]
    return right, bundles, revisions, pairs


@pytest.mark.integration
def test_paired_cli(tmp_path):
    import json
    from hashlib import sha256

    import numpy as np
    from PIL import Image

    from examples.molecule_focus.compare import main

    right, _, revisions, pairs = comparison(tmp_path)
    mapping = tmp_path / "pairs.json"
    mapping.write_text(json.dumps({"revisions": revisions, "pairs": pairs}))
    png = tmp_path / "states.png"
    main(
        [
            str(SOURCE),
            str(right),
            str(mapping),
            str(png),
            "--fade",
            "1",
            "11",
            "0.8",
            "0.1",
        ]
    )
    info = json.loads(png.with_suffix(".anchors.json").read_text())
    assert info["output_sha256"] == sha256(png.read_bytes()).hexdigest()
    with Image.open(png) as im:
        assert im.size == (1440, 720)
        rgb = np.asarray(im)[:, :, :3]
    left, right = info["panels"]
    assert left["projection"]["camera"] == right["projection"]["camera"]
    for side, panel in enumerate((left, right)):
        p = panel["projection"]
        assert panel["structure_fingerprint"] == revisions[side]
        assert p["plan_sha256"] == info["plan_sha256"]
        assert p["viewport_offset_px"] == [side * 720, 0]
        assert p["angstrom_per_pixel"] == pytest.approx(
            2 * p["camera"]["ortho_scale"] / 720
        )
        for key, a in panel["anchors"].items():
            v = np.array(p["world_to_pixel"]) @ [*a["world_A"], 1]
            np.testing.assert_allclose(v[:2] / v[3], a["xy_px"])
            x, y = map(int, a["xy_px"])
            assert side * 720 <= x < (side + 1) * 720 and 0 <= y < 720
            if key in {row[side] for row in pairs}:
                assert rgb[y, x].min() < 200


def test_pair_rejects_stale_incomplete_and_ambiguous_inputs(tmp_path):
    from mat_viewer.display.molecule_focus import paired_focus_plan

    _, bundles, revs, pairs = comparison(tmp_path)
    a, b = pairs
    for revisions, rows, reason in [
        (revs[::-1], pairs, "stale"),
        (revs, [], "nonempty"),
        (revs, [a], "incomplete"),
        (revs, [a, [b[0], a[1]]], "ambiguous"),
        (revs, [a, [b[0], "unknown"]], "stale"),
        (revs, [[a[0], b[1]], [b[0], a[1]]], "incompatible"),
    ]:
        with pytest.raises(ValueError, match=reason):
            paired_focus_plan(*bundles, revisions=revisions, pairs=rows)


def test_repeated_panel_plan_is_stable_and_detached_from_mapping(tmp_path):
    from mat_viewer.display.molecule_focus import paired_focus_plan

    _, bundles, revs, pairs = comparison(tmp_path)
    first, info = paired_focus_plan(
        *bundles, revisions=revs, pairs=pairs, width=480, height=720
    )
    second, _ = paired_focus_plan(
        *bundles, revisions=revs, pairs=pairs, width=480, height=720
    )
    pairs[0][0] = "replaced"
    assert info["plan_sha256"] == first.fingerprint() == second.fingerprint()
    assert first.width == 960


def test_paired_boundary_copies_stay_together():
    from mat_viewer.display.molecule_focus import paired_focus_plan

    bundle = load()
    _, info = focus_plan(bundle, [4], scope="molecule_indices")
    revisions = [info["structure_fingerprint"]] * 2
    c, o = "atom:source:8|disorder:1", "atom:source:12|disorder:1"
    c1, o1 = (key.replace("|disorder", "|image:1,0,0|disorder") for key in (c, o))
    assert info["anchors"][c]["image"] != info["anchors"][o]["image"]
    # A whole-copy exchange across the face is a valid caller choice.
    rows = [(c, c1), (o, o1), (c1, c), (o1, o)]
    paired_focus_plan(bundle, bundle, revisions=revisions, pairs=rows)
    # Exchange only the carbons. Every instance and site still maps bijectively.
    rows = [(c, c1), (o, o), (c1, c), (o1, o1)]
    with pytest.raises(ValueError, match="molecule copy"):
        paired_focus_plan(bundle, bundle, revisions=revisions, pairs=rows)


def test_unequal_copy_counts_require_source_site_pairs(tmp_path):
    import json

    from examples.molecule_focus.compare import main
    from mat_viewer.display.molecule_focus import paired_focus_plan

    # Move the split C-O pair off the boundary. Its two copies become one.
    inside = tmp_path / "inside.cif"
    inside.write_text(
        SOURCE.read_text()
        .replace("0.06 0.20", "0.56 0.20")
        .replace("0.94 0.20", "0.44 0.20")
    )
    bundles = load(), load(inside)
    revisions = [
        focus_plan(b, [4], scope="molecule_indices")[1]["structure_fingerprint"]
        for b in bundles
    ]
    home = ["atom:source:8|disorder:1", "atom:source:12|disorder:1"]
    with pytest.raises(ValueError, match="incomplete instance"):
        paired_focus_plan(*bundles, revisions=revisions, pairs=[[k, k] for k in home])
    pairs = [["atom~m4:a0", "atom~m4:a0"], ["atom~m4:a1", "atom~m4:a1"]]
    for scope, rows, error in [
        ("unknown", pairs, "pair_scope"),
        ("source", pairs[:1], "incomplete source"),
        ("source", pairs * 2, "ambiguous"),
        ("source", [pairs[0], ["missing", pairs[1][1]]], "stale"),
        ("instance", pairs, "stale"),
    ]:
        with pytest.raises(ValueError, match=error):
            paired_focus_plan(
                *bundles, revisions=revisions, pairs=rows, pair_scope=scope
            )
    mapping = tmp_path / "source.json"
    mapping.write_text(
        json.dumps({"revisions": revisions, "pairs": pairs, "pair_scope": "source"})
    )
    output = tmp_path / "source.png"
    main([str(SOURCE), str(inside), str(mapping), str(output)])
    info = json.loads(output.with_suffix(".anchors.json").read_text())
    assert info["pair_scope"] == "source"
    assert info["pairs"] == pairs
    for panel, count in zip(info["panels"], [2, 1], strict=True):
        focus = [a for a in panel["anchors"].values() if a["molecule_index"] == 4]
        assert len(focus) == 2 * count
        assert len({tuple(a["copy_shift"]) for a in focus}) == count


@pytest.mark.parametrize("name", ["scientific_io.cif", "cod_7128430.cif"])
def test_boundary_copies_under_the_first_symmetry_operation_stay_distinct(name):
    # Operation 1 with image shift (1, 0, 0): the selection id is shared by both copies.
    path = Path(__file__).resolve().parents[1] / "fixtures" / name
    bundle = load_structure(path, frame=0).frames[0].bundle
    _plan, details = focus_plan(bundle, [0], scope="molecule_indices", context_style="ball_stick")
    anchors = details["anchors"]
    assert any("|copy:1,0,0" in key for key in anchors)
    places = {tuple(round(x, 4) for x in a["world_A"]) for a in anchors.values()}
    assert len(places) == len(anchors)
    key = next(key for key in anchors if "|copy:" in key)
    _plan, chosen = focus_plan(bundle, [key], scope="molecule", context_style="ball_stick")
    assert chosen["focus"]["molecule_indices"] == [anchors[key]["molecule_index"]]
