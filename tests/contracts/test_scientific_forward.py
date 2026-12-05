"""Symmetry construction, constrained averages and explicit ordered states."""

import json
from zipfile import ZipFile
from pathlib import Path

import numpy as np
import pytest
from ase import Atoms
from ase.io.cif import parse_cif
from io import BytesIO

from mat_viewer.effects import EffectSession
from mat_viewer.effects.errors import ValidationError
from mat_viewer.workbench.artifact_projection import artifact_views, figure_package
from mat_viewer.workbench.service import ScientificWorkbench, import_file
from molcrys_kit.io import read_mol_crystal
from molcrys_kit.operations import (
    MolecularPose, MolecularTemplate, construct_molecular_crystal, prepare_construction_context,
    read_statistical_disorder_companion,
)
from molcrys_kit.structures.symmetry import FractionalAffineOperation


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
PARENT = FIXTURES / "structures" / "synthetic_nacl.cif"
pytestmark = pytest.mark.filterwarnings("ignore:Set OLD_ERROR_HANDLING to false:DeprecationWarning")


def recipe():
    return json.loads((FIXTURES / "scientific_forward_poses.json").read_text(encoding="utf-8"))


def setup_board(tmp_path, filename=PARENT):
    session = EffectSession()
    parent = import_file(session, filename)
    return ScientificWorkbench(session, tmp_path / "artifacts"), parent


def cif_info(cif):
    block = next(iter(parse_cif(BytesIO(cif))))
    return int(block["_symmetry_int_tables_number"]), list(block["_atom_site_type_symbol"])


def test_expanded_and_true_asu_reproduce_mck_and_commit_only_one_revision(tmp_path):
    board, ref = setup_board(tmp_path)
    config = recipe()
    artifact = board.run("construct_molecular_crystal", ref, config)
    assert artifact["status"] == "constructed"
    assert artifact["data"]["pose_analyses"][0]["orbit_multiplicity"] == 2
    assert artifact["data"]["realized_operations"] == 2
    panel = artifact_views(board, artifact["artifact_id"], view_mode="native", cancel=lambda: False)["panels"][0]
    assert {layer["operation_index"] for layer in panel["options"]["symmetry_layers"]} == {0, 1}
    assert panel["src"].startswith("data:image/png;base64,")
    assert not any(name.endswith(".png") for name in artifact["files"])
    ops = [FractionalAffineOperation(np.eye(3) * sign, np.zeros(3)) for sign in (1, -1)]
    ctx = prepare_construction_context(config["cell"], ops, space_group_number=2)
    template = MolecularTemplate(Atoms("CO", positions=[[0, 0, 0], [1.2, 0, 0]]),
                                 identifier="carbonyl", bonds=({"left": 0, "right": 1, "order": 2.},))
    expected = construct_molecular_crystal(ctx, [MolecularPose(template, [.14, .2, .3], anchor=0)])
    for name, group, n_asu in (("ordered/p1.cif", 1, 4), ("ordered/asu.cif", 2, 2)):
        cif = board.artifacts.member(artifact, name)
        sg, symbols = cif_info(cif)
        assert (sg, len(symbols)) == (group, n_asu)
        reconstructed = read_mol_crystal(cif_text=cif.decode("utf-8"))
        assert len(reconstructed.get_site_records()) == len(expected.get_site_records())
        assert np.allclose(reconstructed.lattice, expected.lattice)
    assert board.session.current_ref(ref.id) == ref
    candidate = board.preview(artifact["artifact_id"], 0)
    actual = board.session.checkout_candidate(candidate.candidate_id)
    from mat_viewer.effects.materialize import loaded_crystal_from_crystal
    loaded = loaded_crystal_from_crystal(actual, name="restored-mates")
    assert len(loaded.molcrys_analysis.mol_indices) == 2
    assert [site.site_id for site in actual.get_site_records()] == [site.site_id for site in expected.get_site_records()]
    assert np.allclose(actual.to_ase().positions, expected.to_ase().positions)
    assert len({m["operation_index"] for m in artifact["data"]["members"]}) == 2
    committed = board.session.commit_candidate(candidate.candidate_id, expected_revision=ref.revision)
    assert committed.output_ref.revision == 2


def test_source_molecular_template_uses_sites_and_refuses_periodic_components(tmp_path):
    board, ref = setup_board(tmp_path, Path("docs/qa/urea-default.cif"))
    site = board.session.snapshot(ref).sites[0]
    source_ids = [s.site_id for s in board.session.snapshot(ref).sites if s.molecule_index == site.molecule_index]
    params = {"space_group_number": 1, "templates": [{"identifier": "whole", "source_site_id": site.site_id}],
              "poses": [{"template": "whole", "anchor_fractional": [.45, .4, .35]}]}
    constructed = board.run("construct_molecular_crystal", ref, params)
    assert constructed["status"] == "constructed", constructed["data"]
    candidate = board.preview(constructed["artifact_id"], 0)
    assert [m["source_site_id"] for m in candidate.mappings] == source_ids
    salt = import_file(board.session, PARENT)
    params["templates"][0]["source_site_id"] = board.session.snapshot(salt).sites[0].site_id
    rejected = board.run("construct_molecular_crystal", salt, params)
    assert rejected["status"] == "rejected"
    assert "finite" in rejected["data"]["refusal"]["message"]


def test_rotated_source_bonds_and_thermal_tensors_follow_the_mck_pose(tmp_path):
    from mat_viewer.agent import load_structure
    crystal = load_structure("docs/qa/urea-default.cif").frames[0].bundle.crystal
    first = crystal.molecules[0]
    tensor = np.diag([.04, .08, .13])
    first.set_array("u_cart", np.tile(tensor.reshape(1, 9), (len(first), 1)))
    rotation = np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1]])
    session = EffectSession()
    parent = session.register(crystal, structure_id="template")
    board = ScientificWorkbench(session, tmp_path)
    config = {"space_group_number": 1, "templates": [
        {"identifier": "source", "source_site_id": session.snapshot(parent).sites[0].site_id}
    ], "poses": [{"template": "source", "anchor_fractional": [.5, .5, .5], "orientation": rotation.tolist()}]}
    ordered = board.run("construct_molecular_crystal", parent, config)
    assert ordered["status"] == "constructed", ordered["data"]
    result = session.checkout_candidate(board.preview(ordered["artifact_id"], 0).candidate_id)
    sites = result.get_site_records()
    source = {(b.left_local_index, b.right_local_index): b for b in crystal.get_bond_records() if b.molecule_index == 0}
    for b in result.get_bond_records():
        assert np.allclose(b.vector_A, rotation @ np.array(source[b.left_local_index, b.right_local_index].vector_A))
        assert np.allclose(np.subtract(sites[b.right_global_index].cartesian_position_A,
                                       sites[b.left_global_index].cartesian_position_A), b.vector_A)
    assert np.allclose(result.molecules[0].arrays["u_cart"][0].reshape(3, 3), rotation @ tensor @ rotation.T)
    average = board.run("construct_statistical_disorder", parent, config)
    assert average["status"] == "constructed", average["data"]
    companion = json.loads(board.artifacts.member(average, average["data"]["sidecar_member"]))
    model = read_statistical_disorder_companion(companion)
    assert np.allclose(model.alternatives[0].molecule.arrays["u_cart"][0].reshape(3, 3), rotation @ tensor @ rotation.T)
    assert np.allclose(session.checkout(parent).molecules[0].arrays["u_cart"][0].reshape(3,3), tensor)


def test_special_position_refuses_an_ordered_pose_and_binds_each_average_to_its_companion(tmp_path):
    board, ref = setup_board(tmp_path)
    config = recipe()
    config["poses"][0]["anchor_fractional"] = [0., 0., 0.]
    refusal = board.run("construct_molecular_crystal", ref, config)
    assert refusal["status"] == "rejected" and refusal["structures"] == []
    assert refusal["data"]["pose_analyses"][0]["orientation_multiplicity"] == 2
    average = board.run("construct_statistical_disorder", ref, config)
    assert average["kind"] == "StatisticalDisorderModel" and not average["structures"]
    assert average["data"]["expected_formula"] == {"C": 1., "O": 1.}
    assert sorted(s["occupancy"] for s in average["data"]["average_sites"]) == [.5, .5, 1.]
    assert average["data"]["constraints"]["status"] == "unknown"
    panel = artifact_views(board, average["artifact_id"], cancel=lambda: False)["panels"][0]
    assert panel["viewport_pixels"] == [440, 360]
    assert not any(name.endswith(".png") for name in average["files"])
    selections = {k: states[1]["id"] for k, states in average["data"]["orbits"].items()}
    with pytest.raises(ValidationError):
        board.preview(average["artifact_id"], 0)
    for key, sidecar_key, order in (("projection_member", "sidecar_member", 1), ("asu_member", "asu_sidecar_member", 2)):
        raw = board.artifacts.member(average, average["data"][key])
        companion = board.artifacts.member(average, average["data"][sidecar_key]).decode()
        assert cif_info(raw)[0] == order
        model = read_statistical_disorder_companion(json.loads(companion), cif_text=raw.decode())
        assert model.expected_formula == average["data"]["expected_formula"]
        choice = {"selections": selections, "average_cif": raw.decode(), "companion_text": companion}
        selected = board.run("select_ordered_realization", ref, choice)
        assert selected["data"]["selected_alternatives"] == selections
        assert selected["data"]["representation"] == "ordered_realization"
        assert selected["data"]["realized_operations"] == 1
        assert selected["data"]["asu_member"] is None
        assert selected["inputs"] == []
        handle = board.preview(selected["artifact_id"], 0, destination_ref=ref)
        assert {s.occupancy for s in board.session.checkout_candidate(handle.candidate_id).get_site_records()} == {1.0}
        for bad in ({"selections": {}}, {"average_cif": raw.decode() + "\n"}):
            rejected = board.run("select_ordered_realization", ref, {**choice, **bad})
            assert rejected["status"] == "rejected" and not rejected["files"]
    assert board.session.current_ref(ref.id) == ref


def test_artifact_only_realization_can_be_selected_before_choosing_a_destination(tmp_path):
    from mat_viewer.workbench.artifact_projection import artifact_views

    board = ScientificWorkbench(EffectSession(), tmp_path)
    config = recipe()
    config["poses"][0]["anchor_fractional"] = [0., 0., 0.]
    average = board.run("construct_statistical_disorder", parameters=config)
    assert average["inputs"] == [] and average["status"] == "constructed", average["data"]
    selections = {k: states[0]["id"] for k, states in average["data"]["orbits"].items()}
    operand = {"kind": "StatisticalDisorderModel", "artifact_id": average["artifact_id"]}
    selected = board.run("select_ordered_realization", parameters={"selections": selections}, operand=operand)
    assert selected["status"] == "constructed", selected["data"]
    assert selected["inputs"] == [] and selected["operand"] == operand
    view = artifact_views(board, selected["artifact_id"], cancel=lambda: False)
    assert len(view["panels"]) == 1 and view["panels"][0]["png_sha256"]
    with pytest.raises(ValidationError, match="destination"):
        board.preview(selected["artifact_id"], 0)
    destination = import_file(board.session, PARENT)
    staged = board.preview(selected["artifact_id"], 0, destination_ref=destination)
    assert all(mapping["source_site_id"] is None for mapping in staged.mappings)
    assert board.session.current_ref(destination.id) == destination
    assert board.session.commit_candidate(staged.candidate_id, expected_revision=1).output_ref.revision == 2


def test_partial_occupation_requires_explicit_choice_and_preserves_vacancy(tmp_path):
    board, ref = setup_board(tmp_path)
    config = recipe()
    config.update(operations_xyz=["x,y,z"], space_group_number=1, center_occupation=.65)
    average = board.run("construct_statistical_disorder", ref, config)
    assert average["status"] == "constructed", average["data"]
    states = next(iter(average["data"]["orbits"].values()))
    assert [(item["vacancy"], round(item["weight"], 2)) for item in states] == [(False, .65), (True, .35)]
    average_bytes = board.artifacts.member(average, average["data"]["projection_member"])
    sidecar = board.artifacts.member(average, average["data"]["sidecar_member"])
    orbital = next(iter(average["data"]["orbits"]))
    config = {"selections": {orbital: states[0]["id"]}, "average_cif": average_bytes.decode(), "companion_text": sidecar.decode()}
    result = board.run("select_ordered_realization", ref, config)
    assert result["status"] == "constructed" and result["data"]["site_count"] == 2


def test_invalid_symmetry_and_invalid_joint_constraints_do_not_publish_structures(tmp_path):
    board, ref = setup_board(tmp_path)
    config = recipe()
    config["operations_xyz"] = ["x,y,z", "2*x,y,z"]
    rejected = board.run("construct_molecular_crystal", ref, config)
    assert rejected["status"] == "rejected" and not rejected["files"]
    config = recipe()
    config["poses"][0]["anchor_fractional"] = [0., 0., 0.]
    config.update(correlations={"schema": "molcrys.disorder_constraints.v1",
                  "joints": [{"weight": 1.0, "assignment": {"absent": "other"}}]})
    rejected = board.run("construct_statistical_disorder", ref, config)
    assert rejected["status"] == "rejected" and not rejected["structures"]


def test_changed_raster_or_renderer_build_only_changes_the_figure(tmp_path, monkeypatch):
    from mat_viewer.render import preview

    board, ref = setup_board(tmp_path)
    builds = []
    for renderer, raster in (("build-a", b"A"), ("build-b", b"A"), ("build-b", b"B")):
        calls = []

        def render(*args, **kwargs):
            calls.append(True)
            return raster

        monkeypatch.setattr(preview, "encode_preview_raster", render)
        artifact = board.run("construct_molecular_crystal", ref, recipe())
        assert calls == []
        panel = artifact_views(board, artifact["artifact_id"], view_mode="native", cancel=lambda: False)["panels"][0]
        assert calls == [True]
        figure = figure_package(artifact, {"options": panel["options"], "camera": panel["camera"], "renderer": "cpu"},
                                {"panel.png": raster}, viewer_build=renderer)
        with ZipFile(BytesIO(figure)) as archive:
            evidence = json.loads(archive.read("view.json"))
        assert evidence["artifact_id"] == artifact["artifact_id"]
        builds.append((artifact["artifact_id"], evidence["visualization_id"]))
    assert len({science for science, _ in builds}) == 1
    assert len({figure for _, figure in builds}) == 3
