"""Geometry-native periodic graph and paired-file acceptance on public interfaces."""

import base64
import json
import time
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pytest
from flask import Flask
from PIL import Image

from mat_viewer.api import register_api
from mat_viewer.app import ViewerBackend
from mat_viewer.cli import main
from mat_viewer.effects import EffectSession
from mat_viewer.effects.errors import ValidationError
from mat_viewer.workbench.artifact_projection import artifact_views
from mat_viewer.workbench.periodic_bundles import uploaded_pair
from mat_viewer.workbench.service import ScientificWorkbench
from molcrys_kit.analysis import validate_periodic_bundle
from molcrys_kit.cli.periodic_chain_cmd import load_chain_request
from molcrys_kit.io import read_periodic_bundle
from molcrys_kit.operations import build_periodic_chains


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
CHAIN = FIXTURES / "scientific_chain_winding.json"


def recipe():
    return json.loads(CHAIN.read_text(encoding="utf-8"))


def native_pair(board, manifest, root):
    data = manifest["data"]
    structure = root / Path(data["projection_member"]).name
    sidecar = root / "structure.json"
    structure.write_bytes(board.artifacts.member(manifest, data["projection_member"]))
    sidecar.write_bytes(board.artifacts.member(manifest, data["sidecar_member"]))
    return structure, sidecar


@pytest.mark.parametrize("fmt", ["cif", "extxyz", "xyz", "poscar"])
def test_native_roundtrip_preserves_graph_identity_and_authoritative_bytes(tmp_path, fmt):
    session = EffectSession()
    board = ScientificWorkbench(session, tmp_path / "artifacts")
    config, templates, rules, spec = load_chain_request(CHAIN)
    expected = build_periodic_chains(templates, rules, config["cell"], config["pbc"], spec)
    report = board.run("build_periodic_chains", parameters={**config, "format": fmt})
    assert report["kind"] == "PeriodicBundle" and report["status"] == "constructed"
    assert report["inputs"] == [] and report["structures"] == []
    data = report["data"]
    assert data["cycle_rank"] == expected.graph.cycle_rank == 2
    assert data["winding_cycles"] == [list(w) for w in expected.graph.winding_cycles()] == [[1, 0, 0]] * 2
    assert [(e["left_node"], e["right_node"], tuple(e["right_image_shift"])) for e in data["graph_edges"]] == [
        (edge.left_node, edge.right_node, edge.right_image_shift) for edge in expected.graph.edges]
    assert {i["chain_id"] for i in data["instances"]} == {0, 1}
    structure, sidecar = native_pair(board, report, tmp_path)
    atoms, metadata = read_periodic_bundle(structure, sidecar)
    assert validate_periodic_bundle(atoms, metadata)["winding_cycles"] == data["winding_cycles"]
    assert np.allclose(atoms.positions, expected.atoms.positions)
    assert np.allclose(atoms.cell.array, expected.atoms.cell.array)
    for key in ("atom_id", "chain_id", "fragment_id", "repeat_id"):
        assert atoms.arrays[key].tolist() == expected.atoms.arrays[key].tolist()
    imported = board.run("inspect_periodic_bundle", parameters=uploaded_pair(structure, sidecar))
    assert imported["status"] == "reported"
    assert imported["files"][data["sidecar_member"]] == report["files"][data["sidecar_member"]]
    assert imported["files"][data["projection_member"]] == report["files"][data["projection_member"]]
    assert imported["data"]["graph_edges"] == data["graph_edges"]
    assert all(not path.endswith(".png") for path in imported["files"])
    panel = artifact_views(board, imported["artifact_id"], cancel=lambda: False)["panels"][0]
    assert panel["options"]["total_edges"] == len(data["graph_edges"])
    with Image.open(BytesIO(base64.b64decode(panel["src"].split(",", 1)[1]))) as image:
        assert image.size == (440, 360)
        assert np.std(np.asarray(image.convert("RGB"))) > 2
    with pytest.raises(ValidationError):
        board.preview(report["artifact_id"], 0)
    assert session.counters.commits == 0


def test_chain_construction_can_read_its_cell_and_periodicity_from_a_revision(tmp_path):
    from ase import Atoms
    from molcrys_kit.structures.crystal import MolecularCrystal

    session = EffectSession()
    board = ScientificWorkbench(session, tmp_path)
    config = recipe()
    cell, pbc = config.pop("cell"), config.pop("pbc")
    crystal = MolecularCrystal(cell, [Atoms("He", positions=[[1, 2, 3]])], pbc=pbc)
    parent = session.register(crystal, structure_id="cell-source")
    built = board.run("build_periodic_chains", parent, config)
    assert built["status"] == "constructed", built["data"]
    assert built["operand"] == {"kind": "ConstructionRequest", "source": {"ref": parent.to_dict()}}
    assert built["inputs"][0]["fingerprint"] == session.fingerprint(parent)
    structure, sidecar = native_pair(board, built, tmp_path)
    atoms, _ = read_periodic_bundle(structure, sidecar)
    np.testing.assert_allclose(atoms.cell.array, cell)
    assert atoms.pbc.tolist() == pbc


def test_zero_negative_winding_and_screw_refusals(tmp_path):
    board = ScientificWorkbench(EffectSession(), tmp_path)
    for winding, centers in ((0, [[.1, .1, .5], [.6, .1, .5]]), (-1, [[.55, .1, .5], [.05, .1, .5]])):
        cfg = recipe()
        cfg["spec"].update(target_winding=[winding, 0, 0], instance_centers=centers)
        cfg["rules"][0]["allowed_image_shifts"].append([-1, 0, 0])
        got = board.run("build_periodic_chains", parameters=cfg)
        assert got["data"]["winding_cycles"] == [[winding, 0, 0]] * 2
    cfg = recipe()
    cfg.update(cell=[[8., 0., 0.], [0., 8., 0.], [0., 0., 4.95]])
    cfg["templates"][0]["positions"] = [[4.98, 4., 0.]]
    cfg["templates"][0]["ports"] = []
    cfg["rules"] = []
    cfg["spec"] = {"sequence": ["point"] * 3, "chain_count": 1, "closure": "screw",
                   "target_winding": [0, 0, 1], "min_distance": 2.2,
                   "screw": {"order": 3, "axis": [0., 0., 1.], "angle_deg": 120.,
                             "center": [4., 4., 0.], "translation": [0., 0., 1.65]}}
    built = board.run("build_periodic_chains", parameters=cfg)
    assert built["status"] == "constructed" and built["data"]["winding_cycles"] == [[0, 0, 1]]
    assert len({str(instance["rotation"]) for instance in built["data"]["instances"]}) == 3
    cfg["spec"]["screw"]["angle_deg"] = 110
    conflict = board.run("build_periodic_chains", parameters=cfg)
    assert conflict["status"] == "rejected" and not conflict["files"]


def test_sidecar_loss_and_checksum_mismatch_are_explicit(tmp_path):
    board = ScientificWorkbench(EffectSession(), tmp_path / "artifacts")
    report = board.run("build_periodic_chains", parameters=recipe())
    structure, sidecar = native_pair(board, report, tmp_path)
    pair = uploaded_pair(structure, sidecar)
    text_pair = {"structure_base64": pair["structure_base64"], "sidecar_text": sidecar.read_bytes().decode("utf-8")}
    assert board.run("inspect_periodic_bundle", parameters=pair)["artifact_id"] == board.run(
        "inspect_periodic_bundle", parameters=text_pair)["artifact_id"]
    missing = board.run("inspect_periodic_bundle", parameters={**text_pair, "sidecar_text": "{}"})
    assert missing["status"] == "rejected"
    bad = dict(pair, structure_base64=base64.b64encode(structure.read_bytes() + b"\n").decode())
    assert "checksum" in board.run("inspect_periodic_bundle", parameters=bad)["data"]["refusal"]["message"]
    doc = json.loads(text_pair["sidecar_text"])
    doc["periodic_graph"]["edges"][-1]["right_image_shift"] = [-1, 0, 0]
    result = board.run("inspect_periodic_bundle", parameters={**text_pair, "sidecar_text": json.dumps(doc)})
    assert result["status"] == "rejected" and not result["files"]
    assert "winding" in result["data"]["refusal"]["message"]
    with pytest.raises(ValidationError):
        board.run("composition")


def test_native_cli_and_agent_work_without_a_scientific_scene(tmp_path, capsys):
    path = tmp_path / "built.zip"
    main(["science", "build_periodic_chains", "--params-file", str(CHAIN), "-o", str(path), "--json"])
    cli = json.loads(capsys.readouterr().out)
    with ZipFile(path) as archive:
        structure, sidecar = tmp_path / "renamed.cif", tmp_path / "renamed.json"
        structure.write_bytes(archive.read(cli["data"]["projection_member"]))
        sidecar.write_bytes(archive.read(cli["data"]["sidecar_member"]))
    main(["science", "inspect_periodic_bundle", str(structure), "--sidecar", str(sidecar), "--json"])
    imported = json.loads(capsys.readouterr().out)
    assert imported["kind"] == "PeriodicBundle" and imported["inputs"] == []
    assert imported["data"]["winding_cycles"] == [[1, 0, 0]] * 2
    with ViewerBackend(preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path), names=[]) as backend:
        server = Flask("native-periodic-bundle")
        register_api(type("Dash", (), {"server": server})(), backend)
        client = server.test_client()
        payload = {"capability": "inspect_periodic_bundle", "parameters": uploaded_pair(structure, sidecar)}
        submitted = client.post("/api/v2/science/jobs", json=payload)
        assert submitted.status_code == 202, submitted.get_json()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            status = client.get("/api/v2/science/jobs/" + submitted.get_json()["job_id"]).get_json()
            if status["status"] != "running":
                break
            time.sleep(.025)
        assert status["status"] == "ready", status
        assert status["result"]["artifact_id"] == imported["artifact_id"]
        url = "/api/v2/science/artifacts/" + imported["artifact_id"]
        assert client.post(url + "/preview", json={"index": 0}).status_code == 400
        assert client.post(url + "/bind", json={}).status_code == 400
        assert backend.effect_session().counters.commits == 0
