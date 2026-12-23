"""One occupancy gives one opacity, whichever renderer draws it."""

from __future__ import annotations

from types import SimpleNamespace

import matplotlib.pyplot as plt
import pytest

import mat_viewer.agent as agent
from mat_viewer.render import webgl
from mat_viewer.render.figures import build_figure
from mat_viewer.render.gpu_errors import GPUUnsupportedError
from mat_viewer.render.gpu_packets import lower_to_draw_packets
from mat_viewer.tui.loader_adapter import load_for_tui

from ._cases import hydroxyl_rows, write_cif

# MCK says so when it loads any disordered file.
pytestmark = pytest.mark.filterwarnings(
    "ignore:Structure contains disorder:UserWarning"
)

_STYLES = ("ball_stick", "stick", "wireframe", "ortep")


@pytest.fixture(scope="module")
def path(tmp_path_factory):
    target = tmp_path_factory.mktemp("disorder") / "hydroxyl.cif"
    return write_cif(target, hydroxyl_rows())


@pytest.mark.parametrize("style", _STYLES)
def test_plan_path(path, style):
    extra = {"missing_adp_policy": "sphere"} if style == "ortep" else {}
    structure = agent.load_structure(path)

    def drawn(spec):
        return agent.prepare_render(
            structure, view={"display": "unit_cell"}, render_spec=spec,
        )

    plan = drawn({"style": style, **extra})
    # Wireframe draws no atom for bonded sites, so name the ends from the default.
    sites = {
        p.metadata["atom_index"]: p.metadata for p in drawn({}).primitives
        if p.metadata["kind"] == "atom"
    }
    for atom in plan.primitives:
        if atom.metadata["kind"] == "atom":
            assert atom.rgba[3] == pytest.approx(atom.metadata["occupancy"], abs=1e-6)
    bonds = [p for p in plan.primitives if p.metadata["kind"] == "bond"]
    assert bonds
    for bond in bonds:
        ends = [sites[i] for i in bond.metadata["atom_indices"]]
        split = [a["occupancy"] for a in ends if a["is_disordered"]]
        assert bond.rgba[3] == pytest.approx(min(split, default=1.0), abs=1e-6)


@pytest.mark.parametrize("material", ["mesh", "flat"])
@pytest.mark.parametrize("style", _STYLES)
def test_interactive_figure(path, style, material):
    scene = agent.load_structure(path).frames[0].bundle.scene
    figure = build_figure(scene, {
        **(scene.get("style") or {}), "style": style, "material": material,
        "disorder": "opacity",
    })
    bonds, atoms = set(), set()
    for trace in figure.data:
        role = (trace.meta or {}).get("mv_role")
        if role == "bond" and trace.opacity is not None:
            bonds.add(round(trace.opacity, 6))
        elif role == "atom":
            marker = getattr(trace, "marker", None)
            value = trace.opacity if trace.opacity is not None else marker.opacity
            atoms.add(round(value, 6))
    assert bonds == {.4, .6, 1.0}
    if atoms:  # stick draws no atom bodies; flat ORTEP traces carry no role
        assert atoms == {.4, .6, 1.0}
    elif style == "ortep":
        assert {.4, .6} <= {
            round(t.opacity, 6) for t in figure.data if t.opacity is not None
        }


def test_flat_ortep(path):
    # Imported here: ``ortep`` cannot be the first mat_viewer import (cycle).
    from mat_viewer.ortep.flat_render import render_ortep_flat

    scene = agent.load_structure(path).frames[0].bundle.scene
    figure = render_ortep_flat(scene, {"show_labels": False})
    seen = set()
    for axis in figure.axes:
        for artist in [*axis.patches, *axis.lines]:
            if artist.get_alpha() is not None:
                seen.add(round(artist.get_alpha(), 6))
        for collection in axis.collections:
            for colors in (collection.get_edgecolor(), collection.get_facecolor()):
                seen.update(round(float(c[3]), 6) for c in colors)
    plt.close(figure)
    assert {.4, .6} <= seen
    # 0.72 is the fill every ordered ellipsoid has always had.
    assert seen <= {.4, .6, .72, 1.0, 0.0}


def test_tui_record(path):
    crystal = load_for_tui(str(path))
    for atom in crystal.atoms:
        assert atom.opacity == pytest.approx(atom.occupancy, abs=1e-6)
        assert atom.is_disordered == (atom.occupancy < 1)


def test_standalone_webgl_model(path):
    scene = agent.load_structure(path).frames[0].bundle.scene
    backend = SimpleNamespace(
        get_state=lambda key: {"style": "ball_stick", "structure": "s", "display_options": []},
        scene_for_state=lambda state: scene,
        style_for_state=lambda state, scene=None: dict(scene.get("style") or {}),
        get_camera=lambda key: {},
    )
    model = webgl.viewport_model(backend, "a")
    for atom, site in zip(scene["draw_atoms"], model["atoms"]):
        assert site[8] == pytest.approx(atom["occ"], abs=1e-6)
    assert {round(site[8], 6) for site in model["atoms"]} == {0.4, 0.6, 1.0}
    for link in model["bonds"]:
        ends = [scene["draw_atoms"][link[k]]["occ"] for k in (6, 7)]
        assert link[8] == pytest.approx(min(ends), abs=1e-6)


def test_gpu_packets_refuse_what_they_cannot_fade(path):
    """The GPU backend has no blending; it says so instead of drawing opaque."""
    plan = agent.prepare_render(
        agent.load_structure(path), view={"display": "unit_cell"},
        render_spec={"show_cell": False},
    )
    with pytest.raises(GPUUnsupportedError, match="transparent"):
        lower_to_draw_packets(plan)
    opaque = agent.prepare_render(
        agent.load_structure(path), view={"display": "unit_cell"},
        render_spec={"show_cell": False, "disorder": "none"},
    )
    assert {p.rgba[3] for p in lower_to_draw_packets(opaque).packets} == {1.0}
