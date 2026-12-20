"""Atom labels: shared visibility, slot placement, colour and backend parity.

The scenes are built from primitives at 20 px per Angstrom (orthographic,
camera on +z), so pixel positions are easy to state.
"""

from __future__ import annotations

from dataclasses import replace
import json
import re
import time

import numpy as np
import pytest

from mat_viewer.render.camera import CameraTransform
from mat_viewer.render.contracts import (
    CameraSpec,
    LinePrimitive,
    RenderPlan,
    TextPrimitive,
    ViewportPlan,
)
from mat_viewer.render.cpu.raster import render_rgba
from mat_viewer.render.geometry import cylinder_primitive, ellipsoid_primitive, sphere_primitive
from mat_viewer.render.overlay.label_visibility import (
    VISIBLE_DISC_FRACTION,
    collect_scene,
    project_atoms,
    visible_fractions,
)
from mat_viewer.render.overlay.labels import (
    COVER_LIMIT,
    SLOT_NAMES,
    apply_label_layout,
    contrast_ratio,
    label_draws,
    label_font,
    label_layout,
    label_text_rgba,
    plan_label_layouts,
)

W, H = 200, 160
PPA = 20.0  # px per Angstrom
WHITE = (1.0, 1.0, 1.0, 1.0)


def px(x: float, y: float) -> tuple[float, float, float]:
    """World position (z = 0) of canvas pixel (x, y)."""
    return ((x - W / 2) / PPA, (H / 2 - y) / PPA, 0.0)


def make_plan(
    atoms,
    *,
    bonds=(),
    edges=(),
    width=W,
    height=H,
    background=WHITE,
    placement="slots",
    labels=True,
    camera=None,
    ellipsoids=False,
    scale=1,
    apply=True,
    coarse=False,
) -> RenderPlan:
    """``atoms``: (position, radius_A, rgb[, label]) tuples."""
    primitives = []
    text_rgba = label_text_rgba(background)
    for index, atom in enumerate(atoms):
        position, radius, color, *rest = atom
        text = rest[0] if rest else f"A{index}"
        meta = {"kind": "atom", "atom_index": index, "label": text}
        if ellipsoids:
            primitives.append(
                ellipsoid_primitive(
                    f"atom:{index}", position, np.diag([radius**2 / 2.0] * 3), color,
                    probability=0.5, metadata=meta,
                )
            )
        else:
            primitives.append(
                sphere_primitive(f"atom:{index}", position, radius, color, metadata=meta,
                                 **({"lat_steps": 5, "lon_steps": 8} if coarse else {}))
            )
        if labels:
            primitives.append(
                TextPrimitive(
                    f"label:{index}", position, text, rgba=text_rgba, offset_px=(5.0, -5.0),
                    depth_test=False, metadata={"kind": "atom_label", "atom_index": index},
                )
            )
    for index, (start, end, radius, atom_indices) in enumerate(bonds):
        primitives.append(
            cylinder_primitive(
                f"bond:{index}", start, end, radius, "#888888",
                metadata={"kind": "bond", "atom_indices": tuple(atom_indices)},
            )
        )
    for index, (a, b) in enumerate(edges):
        primitives.append(
            LinePrimitive(
                f"edge:{index}", np.asarray([[a, b]], dtype=float), rgba=(0, 0, 0, 1),
                width_px=2.0, metadata={"kind": "unit_cell"},
            )
        )
    camera = camera or CameraSpec(
        position=(0.0, 0.0, 20.0), target=(0.0, 0.0, 0.0), up=(0.0, 1.0, 0.0),
        ortho_scale=height / 2.0 / PPA,
    )
    plan = RenderPlan(
        width=width, height=height, background=background,
        viewports=(ViewportPlan("main", camera, tuple(primitives)),),
        metadata={"scale": scale, "label_placement": placement},
    )
    return apply_label_layout(plan) if apply and labels else plan


def without_labels(plan: RenderPlan) -> RenderPlan:
    viewport = plan.viewports[0]
    kept = tuple(p for p in viewport.primitives if not isinstance(p, TextPrimitive))
    return replace(plan, viewports=(replace(viewport, primitives=kept),))


def diff_mask(plan: RenderPlan, scale: int = 1) -> np.ndarray:
    on = render_rgba(plan, scale=scale).astype(int)
    off = render_rgba(without_labels(plan), scale=scale).astype(int)
    return np.abs(on - off).sum(axis=2) > 0


def inside(mask: np.ndarray, box, pad: float) -> np.ndarray:
    ys, xs = np.nonzero(mask)
    x0, y0, x1, y1 = box
    return (xs >= x0 - pad) & (xs <= x1 + pad) & (ys >= y0 - pad) & (ys <= y1 + pad)


GREY = "#808080"


# ----------------------------------------------------------------- visibility
def test_label_of_opaque_atom_is_drawn_on_the_cpu_raster():
    plan = make_plan([(px(100, 80), 1.0, GREY)])
    layout = label_layout(plan)
    assert layout.n_placed == 1 and layout.n_hidden == 0
    mask = diff_mask(plan)
    assert mask.sum() > 20  # main drew 0 pixels here: the atom's own sphere culled the label
    assert inside(mask, layout.placed[0].box, 2.0).all()


def test_label_of_atom_hidden_by_another_atom_is_not_drawn():
    plan = make_plan([
        (px(100, 80)[:2] + (-2.0,), 0.5, GREY, "Hidden"),   # fully behind
        ((0.0, 0.0, 0.0), 1.5, GREY, "Front"),
    ])
    layout = label_layout(plan)
    assert [a for a, _t, _r in layout.hidden] == [0]
    assert [p.atom_index for p in layout.placed] == [1]
    assert inside(diff_mask(plan), layout.placed[0].box, 2.0).all()


@pytest.mark.parametrize(("offset", "expected_visible"), [(0.2, 0.127), (0.6, 0.383), (3.0, 1.0)])
def test_visible_fraction_matches_the_analytic_lens(offset, expected_visible):
    plan = make_plan([((0.0, 0.0, 0.0), 1.0, GREY), ((offset, 0.0, 3.0), 1.0, GREY)], labels=False)
    viewport = plan.viewports[0]
    scene = collect_scene(viewport)
    transform = CameraTransform(viewport.camera, W, H)
    fractions = visible_fractions(scene, transform, project_atoms(scene, transform, (W, H)), (W, H))
    assert fractions[0] == pytest.approx(expected_visible, abs=0.1)
    assert fractions[1] == pytest.approx(1.0)


def test_threshold_separates_mostly_hidden_from_partly_hidden_atoms():
    def hidden_atoms(offset):
        plan = make_plan([((0.0, 0.0, 0.0), 1.0, GREY), ((offset, 0.0, 3.0), 1.0, GREY)])
        return [a for a, _t, _r in label_layout(plan).hidden]

    assert 0.127 < VISIBLE_DISC_FRACTION < 0.383
    assert hidden_atoms(0.2) == [0]
    assert hidden_atoms(0.6) == []


def test_own_bonds_never_hide_an_atom_but_other_bonds_do():
    atom = [((0.0, 0.0, 0.0), 0.5, GREY)]
    bond = ((-2.0, 0.0, 2.0), (2.0, 0.0, 2.0), 0.8)
    own = make_plan(atom, bonds=[(*bond, (0, 9))])
    other = make_plan(atom, bonds=[(*bond, (8, 9))])
    assert label_layout(own).n_hidden == 0
    assert [a for a, _t, _r in label_layout(other).hidden] == [0]


def test_translucent_geometry_does_not_hide_an_atom():
    front = sphere_primitive(
        "atom:1", (0.0, 0.0, 3.0), 1.5, GREY, alpha=0.4, metadata={"kind": "atom", "atom_index": 1}
    )
    plan = make_plan([((0.0, 0.0, 0.0), 0.5, GREY)])
    viewport = plan.viewports[0]
    plan = apply_label_layout(
        replace(plan, viewports=(replace(viewport, primitives=(*viewport.primitives, front)),))
    )
    assert label_layout(plan).n_hidden == 0


@pytest.mark.parametrize("projection", ["orthographic", "perspective"])
@pytest.mark.parametrize("ellipsoids", [False, True])
def test_visibility_and_placement_for_projection_and_atom_shape(projection, ellipsoids):
    camera = CameraSpec(
        position=(0.0, 0.0, 20.0), target=(0.0, 0.0, 0.0), up=(0.0, 1.0, 0.0),
        projection=projection, ortho_scale=H / 2.0 / PPA, fov_y_deg=20.0,
    )
    plan = make_plan(
        [((-1.0, 0.0, 0.0), 0.5, GREY), ((1.0, 0.0, 0.0), 0.5, GREY), ((1.0, 0.0, -3.0), 0.3, GREY)],
        camera=camera, ellipsoids=ellipsoids,
    )
    layout = label_layout(plan)
    assert layout.n_placed >= 2
    assert all(p.box[0] >= 0 and p.box[2] <= W for p in layout.placed)


# ------------------------------------------------------------------ depth rule
def test_a_shown_label_is_drawn_completely_over_nearer_geometry():
    # Atom 0's fixed-offset label lies over atom 1, which is nearer to the camera.
    plan = make_plan(
        [(px(60, 80), 0.3, GREY, "Cover"), (px(88, 78)[:2] + (3.0,), 1.0, GREY, "Near")],
        placement="fixed",
    )
    layout = label_layout(plan)
    label = next(p for p in layout.placed if p.atom_index == 0)
    font = label_font(round(8.0 * 96.0 / 72.0))
    from PIL import Image, ImageDraw

    ink = Image.new("L", (W, H), 0)
    ImageDraw.Draw(ink).text(label.origin, "Cover", fill=255, font=font, anchor="ls")
    alpha = np.asarray(ink).astype(float)[..., None] / 255.0
    on = render_rgba(plan)[..., :3].astype(float)
    off = render_rgba(without_labels(plan))[..., :3].astype(float)
    colour = np.asarray(label_text_rgba(WHITE)[:3]) * 255.0
    expected = off * (1.0 - alpha) + colour * alpha
    inked = alpha[..., 0] > 0
    other = next(p for p in layout.placed if p.atom_index == 1).box
    inked[max(int(other[1]) - 2, 0):int(other[3]) + 3, max(int(other[0]) - 2, 0):int(other[2]) + 3] = False
    assert inked.sum() > 30
    # Every inked pixel is the label composited over what is there, including
    # the pixels over the nearer atom: no depth clipping, not even partial.
    assert np.abs(on - expected)[inked].max() <= 6.0
    over_atom = inked & (np.abs(off - 255.0).sum(axis=2) > 30)
    assert over_atom.sum() > 10


# ------------------------------------------------------------------- placement
def crowded_plan(**kwargs):
    rng = np.random.default_rng(3)
    atoms = [
        ((float(x), float(y), 0.0), 0.28, GREY, f"C{i}")
        for i, (x, y) in enumerate(rng.uniform([-4.2, -3.2], [4.2, 3.2], size=(14, 2)))
    ]
    return make_plan(atoms, **kwargs)


def test_placement_is_deterministic_and_independent_of_primitive_order():
    plan = crowded_plan()
    first = label_layout(plan)
    assert first == label_layout(plan)
    viewport = plan.viewports[0]
    shuffled = replace(
        plan, viewports=(replace(viewport, primitives=tuple(reversed(viewport.primitives))),)
    )
    second = label_layout(shuffled)
    assert [(p.semantic_id, p.slot, p.box) for p in first.placed] == [
        (p.semantic_id, p.slot, p.box) for p in second.placed
    ]


def test_every_placed_label_satisfies_the_slot_rules():
    layout = label_layout(crowded_plan())
    assert layout.n_placed >= 8
    assert dict(layout.collisions) == {"label_atom": 0, "label_label": 0, "label_edge": 0, "label_bond": 0}
    boxes = [p.box for p in layout.placed]
    for k, (x0, y0, x1, y1) in enumerate(boxes):
        assert 0 <= x0 and x1 <= W and 0 <= y0 and y1 <= H
        for other in boxes[k + 1:]:
            assert min(x1, other[2]) - max(x0, other[0]) <= 0 or min(y1, other[3]) - max(y0, other[1]) <= 0


def constructed_case(placement):
    atoms = [
        (px(60, 80), 0.3, GREY, "A0"), (px(72, 71), 0.3, GREY, "B1"),    # B1 sits under A0's label
        (px(60, 40), 0.1, GREY, "C2"), (px(66, 40), 0.1, GREY, "D3"),    # C2 and D3 labels overlap
        (px(150, 120), 0.1, GREY, "E4"),                                  # a cell edge crosses E4's label
    ]
    edge = (px(158, 100), px(158, 140))
    return make_plan(atoms, edges=[edge], placement=placement)


def test_collision_counters_on_a_constructed_case():
    fixed = label_layout(constructed_case("fixed"))
    assert dict(fixed.collisions) == {"label_atom": 1, "label_label": 1, "label_edge": 1, "label_bond": 0}
    assert dict(fixed.collisions_fixed_offset) == dict(fixed.collisions)
    slots = label_layout(constructed_case("slots"))
    assert dict(slots.collisions) == {"label_atom": 0, "label_label": 0, "label_edge": 0, "label_bond": 0}
    assert dict(slots.collisions_fixed_offset) == {"label_atom": 1, "label_label": 1, "label_edge": 1, "label_bond": 0}
    assert slots.n_dropped == 0 and slots.n_placed == 5


def test_a_label_avoids_a_cell_edge():
    atom = [(px(100, 80), 0.3, GREY, "E4")]
    free = label_layout(make_plan(atom)).placed[0]
    assert free.slot == "NE"
    # a vertical cell edge through the NE slot
    x_edge = (free.box[0] + free.box[2]) / 2
    blocked = label_layout(make_plan(atom, edges=[(px(x_edge, 20), px(x_edge, 140))])).placed[0]
    assert blocked.slot != "NE"
    assert blocked.box[2] < x_edge - 1 or blocked.box[0] > x_edge + 1


def test_label_that_hides_a_small_atom_is_rejected_but_may_hide_under_ten_percent():
    assert 0.0 < COVER_LIMIT <= 0.1
    # A big atom beside the label: a 14x8 px box hides < 10 % of a 20 px disc, so NE stays legal.
    plan = make_plan([(px(100, 80), 0.3, GREY, "A0"), (px(125, 70), 1.0, GREY, "Big")])
    layout = label_layout(plan)
    assert layout.n_dropped == 0 and dict(layout.collisions)["label_atom"] == 0
    # A small atom under the NE slot forces another slot.
    plan = make_plan([(px(100, 80), 0.3, GREY, "A0"), (px(112, 71), 0.3, GREY, "Small")])
    assert next(p for p in label_layout(plan).placed if p.atom_index == 0).slot != "NE"


def test_labels_without_a_free_slot_are_dropped_reported_and_not_drawn():
    plan = make_plan([((0.0, 0.0, 0.0), 0.2, GREY, "LongerLabel")], width=40, height=40)
    layout = label_layout(plan)
    assert layout.n_dropped == 1 and layout.dropped[0][0] == 0
    assert plan.metadata["labels"]["dropped_atoms"] == [0]
    notices = [w for w in plan.warnings if "dropped" in w]
    assert len(notices) == 1 and "1 of 1 atom labels" in notices[0]
    assert not diff_mask(plan).any()


def test_fixed_placement_never_drops_a_visible_label():
    plan = make_plan([((0.0, 0.0, 0.0), 0.2, GREY, "LongerLabel")], width=40, height=40, placement="fixed")
    assert label_layout(plan).n_dropped == 0
    assert plan.warnings == ()


def test_layout_is_pure_and_accepts_a_trial_camera():
    plan = crowded_plan()
    before = plan.fingerprint()
    camera = plan.viewports[0].camera
    shifted = replace(camera, target=(1.5, 0.0, 0.0))
    a = label_layout(plan)
    b = label_layout(plan, camera=shifted)
    assert plan.fingerprint() == before
    assert [p.box for p in a.placed] != [p.box for p in b.placed]
    assert label_layout(plan, camera=camera, canvas=(W, H)) == a
    assert isinstance(a.cost(), int)


def test_stale_stamp_is_recomputed_when_the_camera_changes():
    plan = crowded_plan()
    viewport = plan.viewports[0]
    assert label_draws(plan, viewport) is not None
    moved = replace(viewport, camera=replace(viewport.camera, target=(1.0, 0.5, 0.0)))
    moved_plan = replace(plan, viewports=(moved,))
    draws = label_draws(moved_plan, moved)
    fresh = label_layout(moved_plan)
    assert {d.primitive.text: d.origin for d in draws} == {p.text: p.origin for p in fresh.placed}


# ---------------------------------------------------------------------- colour
@pytest.mark.parametrize(
    "background",
    [(1, 1, 1, 1), (0, 0, 0, 1), (0.5, 0.5, 0.5, 1), (0.46, 0.46, 0.46, 1), (0.18, 0.2, 0.3, 1),
     (1, 1, 1, 0), (0.9, 0.95, 1.0, 1)],
)
def test_label_colour_is_legible_on_any_background(background):
    colour = label_text_rgba(background)
    alpha = background[3]
    rgb = [alpha * c + (1 - alpha) for c in background[:3]]
    assert contrast_ratio(colour, rgb) >= 4.5


def test_label_colour_does_not_depend_on_the_element():
    plan = make_plan([(px(60, 80), 0.3, "#ffffff"), (px(120, 80), 0.3, "#101010"), (px(60, 40), 0.3, "#e0e0e0")])
    colours = {p.rgba for p in plan.viewports[0].primitives if isinstance(p, TextPrimitive)}
    assert colours == {label_text_rgba(WHITE)}


# --------------------------------------------------------------------- backends
def six_atom_plan(**kwargs):
    atoms = [
        (px(40, 40), 0.35, GREY, "C1"), (px(100, 50), 0.5, GREY, "N2"), (px(160, 40), 0.3, GREY, "O3"),
        (px(60, 110), 0.4, GREY, "H4"), (px(120, 120), 0.5, GREY, "C5"), (px(170, 110), 0.3, GREY, "H6"),
    ]
    return make_plan(atoms, **kwargs)


def ink_edges(mask: np.ndarray, box, pad=3.0):
    ys, xs = np.nonzero(mask)
    keep = inside(mask, box, pad)
    xs, ys = xs[keep], ys[keep]
    return xs.min(), ys.min(), xs.max() + 1, ys.max() + 1


def test_cpu_raster_draws_each_label_at_its_slot_at_any_supersampling():
    for scale in (1, 2):
        plan = six_atom_plan(scale=scale)
        layout = label_layout(plan)
        mask = diff_mask(plan, scale=scale)
        for placed in layout.placed:
            x0, _y0, _x1, y1 = (v * scale for v in placed.box)
            left, _top, _right, bottom = ink_edges(mask, tuple(v * scale for v in placed.box), pad=3.0 * scale)
            assert abs(left - x0) <= 1.5 * scale
            assert abs(bottom - y1) <= 1.5 * scale
        covered = np.zeros_like(mask)
        for placed in layout.placed:
            x0, y0, x1, y1 = (v * scale for v in placed.box)
            covered[max(int(y0) - 3, 0):int(y1) + 4, max(int(x0) - 3, 0):int(x1) + 4] = True
        assert not (mask & ~covered).any()  # no ink anywhere else


def test_matplotlib_and_vector_draw_labels_at_the_shared_origins(monkeypatch, tmp_path):  # noqa: C901
    import matplotlib

    matplotlib.use("Agg", force=True)
    from mat_viewer.render import matplotlib as mpl_backend
    from mat_viewer.render.cpu import vector

    plan = six_atom_plan(coarse=True)  # coarse spheres: the vector backend's BSP is slow
    layout = label_layout(plan)
    expected = {p.text: p.origin for p in layout.placed}
    assert len(expected) == 6

    figure = mpl_backend.build_figure(plan, dpi=100.0)
    texts = {t.get_text(): t.get_position() for t in figure.axes[0].texts}
    assert texts.keys() == expected.keys()
    for text, origin in expected.items():
        assert np.hypot(texts[text][0] - origin[0], texts[text][1] - origin[1]) <= 1.0
    for text in figure.axes[0].texts:
        assert text.get_fontsize() * 100.0 / 72.0 == pytest.approx(8.0 * 96.0 / 72.0)

    recorded = {}
    original = vector.draw_shared_labels

    def spy(axes, draws, *, dpi):
        recorded.update({d.primitive.text: d.origin for d in draws or ()})
        original(axes, draws, dpi=dpi)

    monkeypatch.setattr(vector, "draw_shared_labels", spy)
    target = tmp_path / "labels.svg"
    vector.render_vector(plan, target, format="svg")
    for text, origin in expected.items():
        assert np.hypot(recorded[text][0] - origin[0], recorded[text][1] - origin[1]) <= 1.0
    assert len(re.findall(r'id="text_\d+"', target.read_text())) >= len(expected)


def test_hidden_labels_are_not_drawn_by_matplotlib():
    from mat_viewer.render import matplotlib as mpl_backend

    plan = make_plan([((0.0, 0.0, -2.0), 0.5, GREY, "Hidden"), ((0.0, 0.0, 0.0), 1.5, GREY, "Front")])
    figure = mpl_backend.build_figure(plan, dpi=100.0)
    assert [t.get_text() for t in figure.axes[0].texts] == ["Front"]


def test_plotly_keeps_shown_labels_with_their_slot_direction():
    from mat_viewer.render.plotly import build_figure

    plan = make_plan([((0.0, 0.0, -2.0), 0.5, GREY, "Hidden"), ((0.0, 0.0, 0.0), 1.5, GREY, "Front"),
                      (px(40, 120), 0.3, GREY, "Side")])
    traces = [t for t in build_figure(plan).data if getattr(t, "mode", None) == "text"]
    assert sorted(t.text[0] for t in traces) == ["Front", "Side"]
    slots = {p.text: p.slot for p in label_layout(plan).placed}
    from mat_viewer.render.overlay.labels import PLOTLY_TEXTPOSITION

    for trace in traces:
        assert trace.textposition == PLOTLY_TEXTPOSITION[slots[trace.text[0]]]


def test_text_primitives_that_are_not_atom_labels_keep_the_legacy_path():
    plan = make_plan([(px(100, 80), 0.5, GREY)], labels=False)
    viewport = plan.viewports[0]
    note = TextPrimitive("note", (0.0, 0.0, 5.0), "note", offset_px=(5.0, -5.0), metadata={})
    plan = replace(plan, viewports=(replace(viewport, primitives=(*viewport.primitives, note)),))
    assert diff_mask(plan).any()


def test_labels_without_atom_geometry_keep_the_legacy_text_path():
    plan = make_plan([(px(100, 80), 0.5, GREY)], labels=True)
    viewport = plan.viewports[0]
    bare = replace(
        viewport,
        primitives=tuple(p for p in viewport.primitives if isinstance(p, TextPrimitive)),
    )
    bare_plan = replace(plan, viewports=(bare,))
    assert label_draws(bare_plan, bare) is None
    assert plan_label_layouts(bare_plan) == {}


# ------------------------------------------------------- pipeline and reporting
def test_prepare_render_stamps_the_layout_and_reports_it():
    from mat_viewer.agent import load_structure, prepare_render
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "fixtures" / "structures" / "synthetic_nacl.cif"
    plan = prepare_render(
        load_structure(str(path)), view={"display": "formula_unit"},
        render_spec={"width": 300, "height": 240, "scale": 1, "show_labels": True},
    )
    report = plan.metadata["labels"]
    assert report["requested"] == report["placed"] + report["hidden"] + report["dropped"] > 0
    assert set(report) >= {"placement", "requested", "placed", "hidden", "dropped", "dropped_atoms",
                           "hidden_atoms", "collisions", "collisions_fixed_offset"}
    assert set(report["collisions"]) == {"label_atom", "label_label", "label_edge", "label_bond"}
    statuses = {p.metadata["label_status"] for p in plan.viewports[0].primitives
                if isinstance(p, TextPrimitive)}
    assert statuses <= {"placed", "hidden", "dropped"}
    # The text colour is the contrast-checked one, not the element colour.
    assert {p.rgba for p in plan.viewports[0].primitives if isinstance(p, TextPrimitive)} == {
        label_text_rgba(plan.background)
    }
    off = prepare_render(
        load_structure(str(path)), view={"display": "formula_unit"},
        render_spec={"width": 300, "height": 240, "scale": 1, "show_labels": False},
    )
    assert "labels" not in off.metadata


def test_cli_json_reports_the_label_layout(tmp_path, capsys):
    from pathlib import Path
    from mat_viewer.cli import main

    path = Path(__file__).resolve().parents[1] / "fixtures" / "structures" / "synthetic_nacl.cif"
    for placement in ("slots", "fixed"):
        main(["render", str(path), "-o", str(tmp_path / f"{placement}.png"), "--width", "300",
              "--height", "240", "--scale", "1", "--view", "formula_unit", "--show-labels",
              "--label-placement", placement, "--json"])
        payload = json.loads(capsys.readouterr().out)
        labels = payload["labels"]
        assert labels["placement"] == placement
        assert labels["placed"] + labels["hidden"] + labels["dropped"] == labels["requested"] > 0
        assert {"label_atom", "label_label", "label_edge", "label_bond"} == set(labels["collisions"])
        assert payload["result"]["metadata"]["labels"] == labels
    main(["render", str(path), "-o", str(tmp_path / "nolabels.png"), "--width", "300", "--height", "240",
          "--scale", "1", "--json"])
    assert "labels" not in json.loads(capsys.readouterr().out)


def test_help_teaches_the_placement_switch(capsys):
    from mat_viewer.cli import main

    with pytest.raises(SystemExit):
        main(["render", "--help"])
    text = capsys.readouterr().out
    assert "--label-placement" in text and "slots" in text and "fixed" in text


def test_layout_cost_stays_low_for_hundreds_of_labels():
    rng = np.random.default_rng(0)
    pts = rng.uniform([-4.5, -3.5, -1.0], [4.5, 3.5, 1.0], size=(600, 3))
    plan = make_plan([(tuple(p), 0.2, GREY, f"C{i}") for i, p in enumerate(pts)], apply=False)
    start = time.perf_counter()
    layout = label_layout(plan)
    assert time.perf_counter() - start < 10.0
    assert layout.n_labels == 600
    assert len(SLOT_NAMES) == 13


def test_matplotlib_png_and_cpu_raster_put_the_ink_in_the_same_place():
    from io import BytesIO

    from PIL import Image

    from mat_viewer.render.matplotlib import render as render_matplotlib

    plan = six_atom_plan()

    def decode(candidate):
        return np.asarray(Image.open(BytesIO(render_matplotlib(candidate).data)).convert("RGBA")).astype(int)

    mask = np.abs(decode(plan) - decode(without_labels(plan))).sum(axis=2) > 150
    raster = diff_mask(plan)
    for placed in label_layout(plan).placed:
        a = ink_edges(raster, placed.box)
        b = ink_edges(mask, placed.box)
        assert abs(a[0] - b[0]) <= 1.5 and abs(a[3] - b[3]) <= 1.5, placed.text


def test_a_label_prefers_a_slot_off_the_bonds():
    atom = [(px(100, 80), 0.3, GREY, "A0")]
    free = label_layout(make_plan(atom)).placed[0]
    assert free.slot == "NE"  # nothing in the way: the first compass slot
    bond = (px(104, 66), px(170, 66), 0.15, (8, 9))  # a stick across the NE box only
    plan = make_plan(atom, bonds=[bond])
    layout = label_layout(plan)
    assert layout.n_placed == 1 and layout.n_dropped == 0
    assert layout.placed[0].slot != "NE"
    assert dict(layout.collisions)["label_bond"] == 0
    assert layout.placed[0].slot == "E"  # next free slot in compass order
    # the same bond but with the label forced there would be counted
    fixed = label_layout(make_plan(atom, bonds=[bond], placement="fixed"))
    assert dict(fixed.collisions)["label_bond"] == 1


def test_a_label_on_bonds_everywhere_is_still_placed_and_counted():
    atom = [(px(100, 80), 0.3, GREY, "A0")]
    wide = ((px(0, 80)[0], 0.0, -3.0), (px(200, 80)[0], 0.0, -3.0), 2.0, (8, 9))  # behind the atom
    layout = label_layout(make_plan(atom, bonds=[wide]))
    assert layout.n_placed == 1 and layout.n_dropped == 0
    assert dict(layout.collisions)["label_bond"] == 1
    assert dict(layout.collisions_fixed_offset)["label_bond"] == 1


def test_fade_stubs_and_translucent_bonds_count_as_obstacles():
    atom = [(px(100, 80), 0.3, GREY, "A0")]
    bond = (px(104, 66), px(170, 66), 0.15, (8, 9))
    plan = make_plan(atom, bonds=[bond])
    viewport = plan.viewports[0]
    faded = tuple(
        replace(p, rgba=(*p.rgba[:3], 0.4)) if p.metadata.get("kind") == "bond" else p
        for p in viewport.primitives
    )
    layout = label_layout(replace(plan, viewports=(replace(viewport, primitives=faded),)))
    assert layout.placed[0].slot != "NE"


def test_layout_accepts_cameras_built_from_viewpoint_parameters_without_re_preparing():
    """The hook for a label-aware view search: (axis, sense, vertical, yaw, pitch) -> layout."""
    from mat_viewer.viewpoint.recommend import lattice_camera

    plan = crowded_plan()
    before = plan.fingerprint()
    base = plan.viewports[0].camera
    distance = float(np.linalg.norm(np.asarray(base.position) - np.asarray(base.target)))
    cube = np.diag([10.0, 10.0, 10.0])

    def trial(**view):
        direction, up = lattice_camera(cube, "c", sense=1, vertical="a", **view)
        direction = np.asarray(direction, dtype=float)
        return replace(
            base,
            position=tuple(np.asarray(base.target) + distance * direction / np.linalg.norm(direction)),
            up=tuple(up),
        )

    near, far = trial(yaw=2.0, pitch=2.0), trial(yaw=25.0, pitch=-15.0)
    first, second = label_layout(plan, camera=near), label_layout(plan, camera=far)
    assert [p.box for p in first.placed] != [p.box for p in second.placed]
    assert first == label_layout(plan, camera=near) and second == label_layout(plan, camera=far)
    assert first.key != second.key
    assert plan.fingerprint() == before  # the plan was not re-prepared or changed
