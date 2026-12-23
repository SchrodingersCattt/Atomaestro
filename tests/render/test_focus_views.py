"""Replay, physical bounds and explicit registration of synthetic molecular scenes."""

import json
from hashlib import sha256
from math import dist, nextafter
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from mat_viewer.cli import main
from mat_viewer.display.focus_export import export_focus, interactive_figure
from mat_viewer.display.focus_layout import _scale_length
from mat_viewer.display.molecule_focus import ContextFade, focus_plan, focus_views
from mat_viewer.render.cpu import render_png
from tests.render.test_molecule_focus import SOURCE, comparison, load

pytestmark = pytest.mark.filterwarnings(
    "ignore:Structure contains disorder:UserWarning"
)


def check_projection(panel):
    projection = panel["projection"]
    matrix = np.asarray(projection["world_to_pixel"])
    low, high = np.array(projection["viewport_bounds_px"])
    visible = np.array(projection["visible_bounds_px"])
    assert (low <= visible[0]).all() and (visible[1] <= high).all()
    bar = projection["scale_bar"]
    assert dist(*bar["endpoints_px"]) * projection[
        "angstrom_per_pixel"
    ] == pytest.approx(bar["length_A"])
    for a in panel["anchors"].values():
        result = matrix @ [*a["world_A"], 1]
        np.testing.assert_allclose(result[:2] / result[3], a["xy_px"])
        if a["required"]:
            assert (
                a["in_view"]
                and (low <= a["xy_px"]).all()
                and (high >= a["xy_px"]).all()
            )


def test_detail_cli_replay_and_external_keys(tmp_path):
    path = tmp_path / "first.png"
    main(["focus", str(SOURCE), "--focus", "0", "-o", str(path), "--keys"])
    receipt = path.with_suffix(".anchors.json")
    data = json.loads(receipt.read_text())
    overview, detail = data["panels"]
    assert set(overview["anchors"]) == set(detail["anchors"])
    assert (
        detail["projection"]["angstrom_per_pixel"]
        < overview["projection"]["angstrom_per_pixel"]
    )
    assert any(not a["in_view"] for a in detail["anchors"].values())
    for i, panel in enumerate(data["panels"]):
        check_projection(panel)
        with Image.open(tmp_path / f"first.key-{i}.png") as key:
            assert key.getchannel("A").getextrema() == (0, 255)
    main(
        [
            "focus",
            str(SOURCE),
            "--spec",
            str(receipt),
            "-o",
            str(tmp_path / "again.png"),
        ]
    )
    assert (tmp_path / "again.png").read_bytes() == path.read_bytes()
    assert (
        json.loads((tmp_path / "again.anchors.json").read_text())["plan_sha256"]
        == data["plan_sha256"]
    )


def test_detail_repeat_and_whole_neighbor_fit():
    bundle = load()
    _, info = focus_plan(bundle, [0], scope="molecule_indices", repeat=[2, 1, 1])
    anchors = info["anchors"]
    key = next(k for k, a in anchors.items() if a["molecule_index"] == 4)
    spec = {
        "revisions": [info["structure_fingerprint"]],
        "scope": "molecule_indices",
        "targets": [0],
        "repeat": [2, 1, 1],
        "direction": [0, 1, 0],
        "detail_direction": [0, 0, 1],
        "mode": "detail",
    }
    plan, result = focus_views(bundle, include=[[key]], **spec)
    assert len(plan.viewports[0].primitives) == len(plan.viewports[1].primitives)
    overview, local = result["panels"]
    assert len(anchors) == 48
    assert len({a["site_id"] for a in anchors.values()}) == 24
    assert {
        a["molecule_index"] for a in local["anchors"].values() if a["required"]
    } == {0, 4}
    assert sum(a["required"] for a in local["anchors"].values()) == 6
    check_projection(local)
    assert np.dot(
        overview["projection"]["camera_basis"]["forward"],
        local["projection"]["camera_basis"]["forward"],
    ) == pytest.approx(0)
    with pytest.raises(ValueError, match="stale required"):
        focus_views(bundle, include=[["missing"]], **spec)


def test_registration_preserves_analytic_geometry_and_anchors(tmp_path):
    path, bundles, revs, pairs = comparison(tmp_path)
    transform = [[0, -1, 0, 9], [1, 0, 0, 1], [0, 0, 1, 0], [0, 0, 0, 1]]
    spec = {
        "mode": "overlay",
        "pairs": pairs,
        "revisions": revs,
        "registration": transform,
        "local": True,
        "displacements": True,
        "show_cell": True,
        "width": 360,
        "height": 320,
    }
    plan, receipt = focus_views(*bundles, **spec)
    assert len(plan.viewports) == 1
    left, right = receipt["panels"]
    assert left["projection"] == right["projection"]
    check_projection(left)
    check_projection(right)
    for a in right["anchors"].values():
        np.testing.assert_allclose(
            a["world_A"], (np.array(transform) @ [*a["source_world_A"], 1])[:3]
        )
    for p in plan.primitives:
        if p.metadata.get("state") == 1 and p.metadata.get("kind") == "atom":
            key = p.metadata["instances"][0]
            np.testing.assert_allclose(
                p.metadata["_raster_center"], right["anchors"][key]["world_A"]
            )
    vectors = [p for p in plan.primitives if p.semantic_id.startswith("vector:")]
    assert len(vectors) == len(receipt["displacements"]) == 2
    for (a, b), arrow in zip(pairs, receipt["displacements"], strict=True):
        assert arrow["origin"] == left["anchors"][a]["world_A"]
        assert arrow["end"] == right["anchors"][b]["world_A"]
        assert arrow["endpoints_px"] == [
            left["anchors"][a]["xy_px"],
            right["anchors"][b]["xy_px"],
        ]
    out = tmp_path / "registered.png"
    result = export_focus([SOURCE, path], spec, out)
    assert (
        result["output_sha256"]
        == sha256(out.read_bytes()).hexdigest()
        == render_png(plan).output_sha256
    )
    for matrix in [
        None,
        np.diag([-1, 1, 1, 1]),
        np.diag([2, 1, 1, 1]),
        np.eye(3),
        np.full((4, 4), np.nan),
    ]:
        with pytest.raises(ValueError, match="registration"):
            focus_views(*bundles, **{**spec, "registration": matrix})
    spec.update(pair_scope="source", pairs=[["atom~m0:a0"] * 2, ["atom~m0:a1"] * 2])
    with pytest.raises(ValueError, match="instance"):
        focus_views(*bundles, **spec)


def test_shared_palette_and_alpha_rules_in_the_interactive_plan():
    bundle = load()
    _, info = focus_plan(bundle, [0], scope="molecule_indices")
    plan, result = focus_views(
        bundle,
        mode="single",
        targets=[0],
        scope="molecule_indices",
        revisions=[info["structure_fingerprint"]],
        context_style="ball_stick",
        atom_groups=[{"selector": {"all": True}, "color": "#ff0000", "opacity": 0.7}],
        bond_groups=[{"selector": {"all": True}, "opacity": 0.5}],
        fade=ContextFade(1, 11, 0.8, 0.1),
    )
    fig = interactive_figure(plan)
    assert fig.layout.meta["plan_sha256"] == result["plan_sha256"]
    geometry = [p for p in plan.primitives if p.metadata["kind"] != "scale_bar"]
    assert all(t.name != "scale:line" for t in fig.data)
    for trace, p in zip(fig.data, geometry, strict=True):
        assert trace.opacity == pytest.approx(p.rgba[3])
        assert trace.meta["instances"] == p.metadata["instances"]
        base = 0.7 if p.metadata["kind"] == "atom" else 0.5
        if p.metadata["focus"]:
            assert p.rgba[3] == pytest.approx(base)
        else:
            assert 0 < p.rgba[3] < base
        if p.metadata["kind"] == "atom":
            assert p.rgba[:3] == (1, 0, 0)


def test_duplicate_labels_never_choose_an_instance(monkeypatch):
    from mat_viewer.display import molecule_focus

    bundle = load()
    build = molecule_focus.build_bundle_scene

    def same_labels(*args, **kwargs):
        scene = build(*args, **kwargs)
        return {
            **scene,
            "draw_atoms": [{**atom, "label": "shared"} for atom in scene["draw_atoms"]],
        }

    monkeypatch.setattr(molecule_focus, "build_bundle_scene", same_labels)
    _, data = focus_plan(bundle, ["atom:source:8|disorder:1"], scope="molecule")
    assert data["focus"]["molecule_indices"] == [4]
    assert len(data["anchors"]) == 40
    with pytest.raises(ValueError, match="stale"):
        focus_plan(bundle, ["shared"], scope="molecule")


def test_ortep_uses_declared_displacements_and_keeps_wireframe():
    from tests.render.test_molecule_focus_recipe import UREA

    p, info = focus_plan(load(UREA), [1], scope="molecule_indices", focus_style="ortep")
    assert p.metadata["ortep_adp"]["mode"] == "crystallographic"
    assert {q.metadata.get("_raster_shape") for q in p.primitives} == {
        "ellipsoid",
        "cylinder",
        None,
    }
    assert info["focus_style"] == "ortep"
    with pytest.raises(ValueError, match="ORTEP requires"):
        focus_plan(load(), [0], scope="molecule_indices", focus_style="ortep")


@pytest.mark.integration
def test_publication_size_detail_scale_and_pixels(tmp_path):
    bundle = load()
    _, info = focus_plan(bundle, [0], scope="molecule_indices")
    side = round(85 * 300 / 25.4)
    plan, data = focus_views(
        bundle,
        mode="detail",
        revisions=[info["structure_fingerprint"]],
        targets=[0],
        scope="molecule_indices",
        width=side,
        height=side,
        context_opacity=0,
    )
    path = tmp_path / "detail.png"
    render_png(plan, path)
    with Image.open(path) as im:
        assert im.size == (2 * side, side)
        rgb = np.asarray(im)[:, :, :3]
        for panel in data["panels"]:
            check_projection(panel)
            line = panel["projection"]["scale_bar"]["endpoints_px"]
            x, y = np.mean(line, axis=0).astype(int)
            assert rgb[y, x].max() < 60
            for a in panel["anchors"].values():
                if a["molecule_index"] == 0:
                    x, y = np.array(a["xy_px"]).astype(int)
                    assert rgb[y, x].min() < 180


def test_scale_length_at_decade_boundaries():
    for decade in (1e-323, 0.01, 100.0):
        assert _scale_length(nextafter(decade, 0)) == decade / 2
        assert _scale_length(decade) == decade


def test_focus_cli_preserves_previous_bundle_on_invalid_destination(tmp_path):
    image = tmp_path / "foo.png"
    receipt = image.with_suffix(".anchors.json")
    html = image.with_suffix(".html")
    args = ["focus", str(SOURCE), "-o", str(image), "--focus"]
    main([*args, "0"])
    before = image.read_bytes(), receipt.read_bytes()
    assert json.loads(before[1])["output_sha256"] == sha256(before[0]).hexdigest()

    def rejected():
        with pytest.raises(SystemExit) as error:
            main([*args, "4", "--html"])
        assert error.value.code == 2
        assert (image.read_bytes(), receipt.read_bytes()) == before

    html.mkdir()
    rejected()
    html.rmdir()
    html.hardlink_to(receipt)
    rejected()
    html.unlink()
    html.write_bytes(b"previous")
    html.chmod(0o444)
    try:
        rejected()
        assert html.read_bytes() == b"previous"
    finally:
        html.chmod(0o644)


@pytest.mark.parametrize("failure", ["key", "publish"])
def test_focus_cli_preserves_bundle_on_late_failure(tmp_path, monkeypatch, failure):
    image = tmp_path / "foo.png"
    receipt = image.with_suffix(".anchors.json")
    image.write_bytes(b"previous image")
    receipt.write_bytes(b"previous receipt")
    before = set(tmp_path.iterdir())
    original = Path.replace
    calls = []

    def fail_key(*args):
        calls.append("key")
        raise OSError("key failed")

    def replace(path, destination):
        if destination == receipt:
            calls.append("publish")
            raise OSError("receipt failed")
        return original(path, destination)

    if failure == "key":
        monkeypatch.setattr("mat_viewer.display.focus_export._key", fail_key)
    else:
        monkeypatch.setattr(Path, "replace", replace)
    with pytest.raises(SystemExit) as error:
        main(["focus", str(SOURCE), "--focus", "4", "-o", str(image), "--keys"])
    assert error.value.code == 2 and calls == [failure]
    assert image.read_bytes() == b"previous image"
    assert receipt.read_bytes() == b"previous receipt"
    assert set(tmp_path.iterdir()) == before
