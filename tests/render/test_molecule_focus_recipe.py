"""Source identity, whole molecules and opacity in the CPU focus example."""

import json
from hashlib import sha256
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

import mat_viewer.render as rendering
from examples.molecule_focus.render import focus_plan, main
from mat_viewer.agent import load_structure
from mat_viewer.effects.refs import StructureRef
from mat_viewer.effects.snapshot import snapshot_from_crystal
from mat_viewer.loader import build_bundle_scene
from mat_viewer.render import CameraSpec, LinePrimitive, TriangleMeshPrimitive
from mat_viewer.render.camera import CameraTransform
from mat_viewer.render.picking import atom_instance_id

FIXTURES = Path(__file__).parents[1] / "fixtures"
UREA = FIXTURES.parents[1] / "examples" / "molecule_focus" / "urea_1008775.cif"


@pytest.mark.integration
def test_urea_png_maps_each_instance_to_final_pixels(tmp_path):
    output = tmp_path / "urea.png"
    main([str(UREA), str(output), "--focus", "1", "--context-opacity", "0.45"])
    payload = json.loads(output.with_suffix(".anchors.json").read_text())
    assert payload["output_sha256"] == sha256(output.read_bytes()).hexdigest()
    assert payload["focus"] == {"molecule_indices": [1]}
    with Image.open(output) as image:
        assert list(image.size) == payload["image_size_px"]
        assert np.asarray(image)[:, :, :3].min() < 128
    camera = CameraSpec(**payload["camera"])
    assert camera.projection == "orthographic"
    width, height = payload["image_size_px"]
    assert payload["px_per_angstrom"] == pytest.approx(height / (2 * camera.ortho_scale))
    points = list(payload["anchors"].values())
    assert {p["molecule_index"] for p in points} == {0, 1}
    assert len({(p["site_id"], tuple(p["image"])) for p in points}) == len(points)
    assert len({p["site_id"] for p in points}) == 16
    projected = CameraTransform(camera, width, height).project_world([p["world_A"] for p in points])
    assert projected.visible.all()
    np.testing.assert_allclose(projected.xy, [p["xy_px"] for p in points])
    if hasattr(rendering, "projection_payload"):
        projection = json.loads(output.with_suffix(".projection.json").read_text())
        assert projection["plan_sha256"] == payload["plan_sha256"]
        assert projection["px_per_angstrom"] == pytest.approx(payload["px_per_angstrom"])
        matrix = np.asarray(projection["world_to_pixel"])
        pixels = np.asarray([p["world_A"] + [1] for p in points]) @ matrix.T
        np.testing.assert_allclose(pixels[:, :2] / pixels[:, 3:], projected.xy)


@pytest.mark.filterwarnings("ignore:Structure contains disorder:UserWarning")
def test_disorder_across_a_skewed_cell_keeps_images_bonds_and_weights():
    bundle = load_structure(FIXTURES / "synthetic_scope_disorder.cif", frame=0).frames[0].bundle
    ref = StructureRef("source", 1)
    before = snapshot_from_crystal(bundle.crystal, ref=ref)
    # A previous use of the bundle may have disabled occupancy weighting.
    scene = build_bundle_scene(
        bundle, display_mode="unit_cell", preset={"style": {"disorder": "none"}}
    )
    assert scene["style"]["disorder"] == "none"
    atoms = scene["draw_atoms"]
    selected = next(a["_source_molecule_index"] for a in atoms if a["dg"] == "1")
    plan, details = focus_plan(bundle, [selected], context_opacity=0.4)
    assert scene["style"]["disorder"] == "none"
    again, _ = focus_plan(bundle, [selected], context_opacity=0.4)
    assert again.fingerprint() == plan.fingerprint()
    assert before.fingerprint == details["structure_fingerprint"]
    assert before.fingerprint == snapshot_from_crystal(bundle.crystal, ref=ref).fingerprint
    anchors = details["anchors"]
    assert set(anchors) == {atom_instance_id(a) for a in atoms}
    focus = {i for i, a in enumerate(atoms) if a["_source_molecule_index"] == selected}
    assert len(focus) == 4  # the same C–O at both faces
    assert {(a["part"], a["occupancy"]) for a in anchors.values()} == {
        (None, 1.0),
        ("1", 0.6),
        ("2", 0.4),
    }
    spheres = {p.metadata["atom_index"]: p for p in plan.primitives if p.metadata["kind"] == "atom"}
    assert set(spheres) == focus
    assert all(p.rgba[3] == pytest.approx(0.6) for p in spheres.values())

    bonds = {(b["i"], b["j"]): b for b in scene["bonds"]}
    seen = set()
    for p in plan.primitives:
        if p.metadata["kind"] != "bond":
            continue
        i, j = p.metadata["atom_indices"]
        seen.add((i, j))
        if i in focus:
            assert j in focus and isinstance(p, TriangleMeshPrimitive)
            left, right = (anchors[atom_instance_id(atoms[k])] for k in (i, j))
            assert left["image"] != right["image"]
            length = np.linalg.norm(np.subtract(left["world_A"], right["world_A"]))
            assert length == pytest.approx(1.44)
            assert p.rgba[3] == pytest.approx(0.6)
        else:
            assert isinstance(p, LinePrimitive)
            assert p.rgba[3] == pytest.approx(0.4 * bonds[i, j]["occ"])
    assert seen == set(bonds)


def test_focus_rejects_invalid_selectors_opacity_and_incompatible_context():
    bundle = load_structure(UREA, frame=0).frames[0].bundle
    for selection in ([], [-1], [True], [0.5], [0, 99]):
        with pytest.raises(ValueError, match="molecule indices"):
            focus_plan(bundle, selection)
    for opacity in (-0.1, 1.1, float("nan")):
        with pytest.raises(ValueError, match="context_opacity"):
            focus_plan(bundle, [0], context_opacity=opacity)
    for filename, message in (
        ("synthetic_nacl.cif", "rank zero"),
        ("synthetic_triclinic.cif", "isolated context atom"),
    ):
        source = load_structure(FIXTURES / "structures" / filename, frame=0)
        with pytest.raises(ValueError, match=message):
            focus_plan(source.frames[0].bundle, [0])
