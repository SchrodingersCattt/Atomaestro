"""MCK parity, finite images, mapped endpoints, geometric refusals and portable playback."""

from __future__ import annotations

import json
import time
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pytest
from ase import Atoms
from ase.io import read
from flask import Flask
from molcrys_kit.io import read_extxyz
from molcrys_kit.operations import interpolate_crystal, interpolate_crystal_vc
from molcrys_kit.structures import MolecularCrystal

from mat_viewer.api import register_api
from mat_viewer.app import ViewerBackend
from mat_viewer.effects import EffectSession
from mat_viewer.workbench.service import ScientificWorkbench, import_file


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
START = FIXTURES / "scientific_path_start.cif"
END = FIXTURES / "scientific_path_end.cif"


def fixture_site_map(session, source, target):
    """The three named fixture atoms explicitly keep identity between the two CIFs."""
    source_sites = session.snapshot(source).sites
    target_sites = session.snapshot(target).sites
    target_by_label = {site.label: site.site_id for site in target_sites}
    assert set(target_by_label) == {site.label for site in source_sites} == {"O1", "H1", "Cl1"}
    assert len(source_sites) == len(target_sites) == len(target_by_label)
    return {site.site_id: target_by_label[site.label] for site in source_sites}


@pytest.fixture
def setup_path(tmp_path):
    session = EffectSession()
    a, b = [
        import_file(session, p, structure_id=n) for p, n in ((START, "a"), (END, "b"))
    ]
    return ScientificWorkbench(session, tmp_path), a, b


def read_trajectory(board, artifact, tmp_path):
    assert artifact["status"] == "constructed", artifact["data"]
    path = tmp_path / "roundtrip.extxyz"
    path.write_bytes(board.artifacts.member(artifact, artifact["data"]["trajectory"]))
    return path, read(path, index=":")


def test_cancel_while_materializing_frames_publishes_no_partial_path(
    setup_path, monkeypatch
):
    from mat_viewer.effects.errors import OperationRejected
    from mat_viewer.workbench import path_records

    board, a, b = setup_path
    writes = []
    original = path_records.write

    def written(*args, **kwargs):
        writes.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(path_records, "write", written)
    with pytest.raises(OperationRejected, match="cancelled"):
        board.run(
            "interpolate_crystal",
            a,
            {"n_images": 12},
            target_ref=b,
            cancelled=lambda: bool(writes),
        )
    assert len(writes) == 1
    assert not list(board.artifacts.directory.glob("*.zip"))
    assert board.session.counters.commits == 0


@pytest.mark.parametrize("method", ["se3_screw", "com_so3", "slerp"])
def test_all_rigid_frames_match_mck_and_cif_extxyz_members(
    setup_path, tmp_path, method
):
    board, a, b = setup_path
    session = board.session
    before = [session.snapshot(ref).fingerprint for ref in (a, b)]
    mapping = fixture_site_map(session, a, b)
    params = {"n_images": 5, "method": method}
    artifact = board.run("interpolate_crystal", a, params, target_ref=b)
    file, actual = read_trajectory(board, artifact, tmp_path)
    direct = interpolate_crystal(
        session.checkout(a), session.checkout(b), method=method, n_images=5
    )
    restored = read_extxyz(str(file), index=":")
    assert artifact["kind"] == "Path"
    assert artifact["structures"] == []
    data = artifact["data"]
    assert [p["target_index"] for p in data["correspondence"]] == [1, 2, 0]
    assert data["correspondence"][0]["target_site_image"] == [1, 0, 0]
    assert data["endpoint_max_error_A"]["target"] < 1.0e-10
    assert len(actual) == len(restored) == len(data["frames"]) == len(direct) == 5
    assert data["mapping_method"] == "molcryskit_unique_graph"
    native = [board.artifacts.member(artifact, row["native_member"]) for row in data["frames"]]
    assert b"".join(native) == board.artifacts.member(artifact, data["trajectory"])
    for i, (atoms, crystal, expected, record) in enumerate(
        zip(actual, restored, direct, data["frames"])
    ):
        np.testing.assert_allclose(
            atoms.positions, expected.to_ase().positions, atol=1.0e-8
        )
        np.testing.assert_allclose(
            crystal.to_ase().positions, expected.to_ase().positions, atol=1.0e-8
        )
        assert list(atoms.arrays["mck_atom_id"]) == list(mapping)
        np.testing.assert_allclose(record["bounds_A"], [atoms.positions.min(axis=0), atoms.positions.max(axis=0)], atol=1.e-8)
        assert list(atoms.arrays["target_site_id"]) == list(mapping.values())
        assert record["lambda"] == atoms.info["path_lambda"] == i / 4.0
        assert "time" not in atoms.info
        preview = read(
            BytesIO(board.artifacts.member(artifact, record["member"])), format="cif"
        )
        # CIF readers may choose the home image for a site crossing the a face.
        delta = preview.get_scaled_positions() - atoms.get_scaled_positions()
        np.testing.assert_allclose(delta - np.rint(delta), 0.0, atol=1.0e-7)
        assert record["warnings"] == [] and record["hard_clash_count"] == 0
    assert [session.snapshot(ref).fingerprint for ref in (a, b)] == before
    assert session.counters.commits == 0
    assert board.run("interpolate_crystal", a, params, target_ref=b) == artifact


def test_variable_cell_geodesic_tracks_the_mck_endpoint_lattice(setup_path, tmp_path):
    board, a, b = setup_path
    target = board.session.checkout(b)
    target.lattice = np.array([[13.0, 0.0, 0.0], [0.7, 10.0, 0.0], [0.0, 0.2, 14.0]])
    for mol in target.molecules:
        mol.set_cell(target.lattice, scale_atoms=False)
    varied = board.session.register(target, structure_id="variable")
    path = board.run("interpolate_crystal_vc", a, {"n_images": 4}, target_ref=varied)
    _, actual = read_trajectory(board, path, tmp_path)
    direct = interpolate_crystal_vc(board.session.checkout(a), target, n_images=4)
    for frame, expected in zip(actual, direct):
        np.testing.assert_allclose(
            frame.positions, expected.to_ase().positions, atol=1.0e-8
        )
        np.testing.assert_allclose(frame.cell, expected.lattice, atol=1.0e-8)
    assert not np.allclose(actual[0].cell, actual[-1].cell)
    assert (
        board.run("interpolate_crystal", a, {}, target_ref=varied)["status"]
        == "rejected"
    )


@pytest.mark.parametrize("name", ["interpolate_conformer", "symmetry_path"])
def test_public_internal_and_symmetry_geometry_match_each_frame(
    setup_path, tmp_path, name
):
    from molcrys_kit.operations import (
        SymmetryPathConfig,
        generate_collective_symmetry_path,
        interpolate_molecule_with_internal_dofs,
    )
    from molcrys_kit.structures import FractionalAffineOperation

    board, a, b = setup_path
    start, target = (board.session.checkout(ref) for ref in (a, b))
    opts = {"n_images": 4, "site_map": fixture_site_map(board.session, a, b)}
    if name == "symmetry_path":
        opts.update(
            rotation=[[0, -1, 0], [1, 0, 0], [0, 0, 1]], translation=[0.4, -0.36, 0.0]
        )
        affine = FractionalAffineOperation(opts["rotation"], opts["translation"])
        expected = generate_collective_symmetry_path(
            start,
            affine,
            target=target,
            config=SymmetryPathConfig(method="se3_screw", n_images=4),
        )
        direct = [frame.to_ase().positions for frame in expected]
    else:
        direct = [
            m.positions
            for m in interpolate_molecule_with_internal_dofs(
                start.molecules[0], target.molecules[0], n_images=4
            )
        ]
    record = board.run(name, a, opts, target_ref=b)
    _, frames = read_trajectory(board, record, tmp_path)
    for frame, positions in zip(frames, direct):
        np.testing.assert_allclose(frame.positions, positions, atol=1.0e-8)


def test_single_source_declared_symmetry_generates_its_own_endpoint(
    setup_path, tmp_path
):
    board, a, _ = setup_path
    artifact = board.run(
        "generate_symmetry_path",
        a,
        {
            "n_images": 3,
            "rotation": np.eye(3, dtype=int).tolist(),
            "translation": [0.15, 0.1, 0.0],
        },
    )
    _, frames = read_trajectory(board, artifact, tmp_path)
    assert artifact["data"]["diagnostics"]["symmetry"][
        "target_generated_from_operation"
    ]
    np.testing.assert_allclose(
        frames[-1].positions - frames[0].positions,
        np.tile([1.8, 1.2, 0.0], (3, 1)),
        atol=1.0e-8,
    )
    provenance = json.loads(board.artifacts.member(artifact, "path.json"))
    assert provenance["source_fingerprint"] == board.session.snapshot(a).fingerprint
    assert provenance["target_fingerprint"] == frames[-1].info["target_fingerprint"]


def _molecule(symbols, coords, cell=18.0):
    atoms = Atoms(
        symbols=symbols,
        positions=np.asarray(coords) + [7.0, 7.0, 7.0],
        cell=[cell] * 3,
        pbc=True,
    )
    return MolecularCrystal.from_ase(atoms)


def _register(system, a, b):
    left = system.register(a, structure_id="start")
    right = system.register(b, structure_id="end")
    mapping = {
        s.site_id: t.site_id
        for s, t in zip(system.snapshot(left).sites, system.snapshot(right).sites)
    }
    return left, right, mapping


def test_declared_reactive_change_and_flat_mck_extxyz(tmp_path):
    from molcrys_kit.operations import (
        BondChange,
        ReactivePathConfig,
        RigidGroup,
        interpolate_reactive_path,
    )

    session = EffectSession()
    start = _molecule(["H", "F"], [[0, 0, 0], [2.5, 0, 0]])
    target = _molecule(["H", "F"], [[0, 0, 0], [0.92, 0, 0]])
    a, b, mapping = _register(session, start, target)
    board = ScientificWorkbench(session, tmp_path)
    opts = {
        "n_images": 5,
        "site_map": mapping,
        "rigid_groups": [{"sites": [next(iter(mapping))]}],
        "bond_changes": [
            {"sites": list(mapping), "reactant_bonded": False, "product_bonded": True}
        ],
    }
    result = board.run("reactive_path", a, opts, target_ref=b)
    _, frames = read_trajectory(board, result, tmp_path)
    direct = interpolate_reactive_path(
        start,
        target,
        product_index_by_reactant=[0, 1],
        rigid_groups=[RigidGroup((0,))],
        bond_changes=[BondChange(0, 1, False, True)],
        config=ReactivePathConfig(n_images=5),
    )
    for actual, expected in zip(frames, direct.images):
        np.testing.assert_allclose(actual.positions, expected.positions, atol=1.0e-8)
        assert "molecule_index" not in actual.arrays
        assert "reactant_molecule_index" in actual.arrays
    recorded = json.loads(board.artifacts.member(result, "reactive.json"))
    assert recorded["bond_changes"] == direct.metadata["bond_changes"]
    for opt, reason in (
        ({**opts, "bond_changes": []}, "declare each"),
        ({**opts, "site_map": {}}, "explicit pair"),
    ):
        refusal = board.run("reactive_path", a, opt, target_ref=b)
        assert refusal["status"] == "rejected" and reason in refusal["data"]["reason"]
        assert refusal["files"] == {}


def test_ambiguous_symmetry_and_mismatched_endpoints_need_identity(tmp_path):
    session = EffectSession()
    first = _molecule("OH2", [[0, 0, 0], [0.96, 0, 0], [-0.23, 0.92, 0]])
    second = first.copy()
    second.molecules[0].translate([0.3, 1.1, 0.0])
    a, b, mapping = _register(session, first, second)
    board = ScientificWorkbench(session, tmp_path)
    refusal = board.run("interpolate_crystal", a, {}, target_ref=b)
    assert refusal["status"] == "rejected" and "nonunique" in refusal["data"]["reason"]
    assert (
        board.run(
            "interpolate_crystal", a, {"n_images": 2, "site_map": mapping}, target_ref=b
        )["status"]
        == "constructed"
    )
    inverted = _molecule("OCH", [[0, 0, 0], [1.3, 0, 0], [2.4, 0, 0]])
    other = session.register(inverted, structure_id="nonisomorphic")
    refusal = board.run(
        "interpolate_crystal", a, {"site_map": mapping}, target_ref=other
    )
    assert refusal["status"] == "rejected" and not refusal["files"]


def test_intersecting_paths_report_the_mck_clash_at_its_frame(tmp_path):
    session = EffectSession()
    start = _molecule(["He", "Ne"], [[-2.0, 0.0, 0.0], [2.0, 0.0, 0.0]])
    target = _molecule(["He", "Ne"], [[2.0, 0.0, 0.0], [-2.0, 0.0, 0.0]])
    a, b, mapping = _register(session, start, target)
    board = ScientificWorkbench(session, tmp_path)
    artifact = board.run(
        "interpolate_crystal", a, {"site_map": mapping, "n_images": 3}, target_ref=b
    )
    assert artifact["status"] == "constructed", artifact["data"]
    frames = artifact["data"]["frames"]
    assert [f["hard_clash_count"] for f in frames] == [0, 1, 0]
    assert frames[1]["warnings"]
    collision = artifact["data"]["diagnostics"]["hard_clashes"][0]
    assert collision["index"] == 1
    assert set(collision["pairs"][0]["source_site_ids"]) == set(mapping)


def test_mirrored_tetrahedron_is_rejected_by_rigid_and_conformer(tmp_path):
    vectors = np.array(
        [[1.0, 1.0, 1.0], [-1.0, -1.0, 1.0], [-1.0, 1.0, -1.0], [1.0, -1.0, -1.0]]
    ) / np.sqrt(3.0)
    coords = np.vstack(
        [np.zeros(3), vectors * np.array([1.1, 1.38, 1.75, 1.92])[:, None]]
    )
    session = EffectSession()
    a, b, mapping = _register(
        session,
        _molecule(["C", "H", "F", "Cl", "Br"], coords),
        _molecule(["C", "H", "F", "Cl", "Br"], -coords),
    )
    board = ScientificWorkbench(session, tmp_path)
    for name, text in (
        ("interpolate_crystal", "proper-rigid"),
        ("interpolate_conformer", "handedness"),
    ):
        result = board.run(name, a, {"n_images": 5, "site_map": mapping}, target_ref=b)
        assert result["status"] == "rejected", result["data"]
        assert text in result["data"]["reason"] and not result["files"]
    op = {
        "n_images": 3,
        "site_map": mapping,
        "rotation": [[-1, 0, 0], [0, -1, 0], [0, 0, -1]],
        "translation": [14 / 18] * 3,
    }
    mirrored = board.run("symmetry_path", a, op, target_ref=b)
    assert mirrored["status"] == "rejected"


def test_explicit_ring_edges_are_validated(tmp_path):
    theta = np.arange(6) * np.pi / 3.0
    coords = np.c_[
        1.50 * np.cos(theta), 1.50 * np.sin(theta), 0.16 * (-1.0) ** np.arange(6)
    ]
    session = EffectSession()
    left = _molecule("C6", coords)
    # A small puckering change retains the complete cyclic bond graph.
    right = _molecule("C6", coords * [1.0, 1.0, 0.7])
    a, b, mapping = _register(session, left, right)
    board = ScientificWorkbench(session, tmp_path)
    from molcrys_kit.operations import best_atom_mapping

    ids = [s.site_id for s in session.snapshot(a).sites]
    target_ids = [s.site_id for s in session.snapshot(b).sites]
    selected = {
        sid: target_ids[i]
        for sid, i in zip(ids, best_atom_mapping(left.molecules[0], right.molecules[0]))
    }
    opts = {"n_images": 5, "site_map": selected, "ring_sites": ids}
    result = board.run("interpolate_conformer", a, opts, target_ref=b)
    assert result["status"] == "constructed", result["data"]
    assert (
        result["data"]["diagnostics"]["conformers"][0]["max_ring_bond_deviation_A"]
        < 0.1
    )
    for extra in (
        {"ring_sites": [ids[0], ids[2], ids[4]]},
        {"torsion_bonds": [ids[:2]]},
    ):
        invalid = board.run("interpolate_conformer", a, {**opts, **extra}, target_ref=b)
        assert invalid["status"] == "rejected" and not invalid["files"]


def test_cli_and_rest_path_artifacts_have_identical_scientific_members(
    tmp_path, capsys
):
    from mat_viewer.cli import main

    opts = {"n_images": 3}
    local = tmp_path / ".local"
    local.mkdir()
    (local / "catalog.local.json").write_text(
        json.dumps(
            {
                "structures": {
                    "source": {"cif_path": str(START)},
                    "target": {"cif_path": str(END)},
                }
            }
        ),
        encoding="utf-8",
    )
    main(
        [
            "science",
            "interpolate_crystal",
            str(START),
            "--target",
            str(END),
            "--params-json",
            json.dumps(opts),
            "-o",
            str(tmp_path / "cli.zip"),
            "--json",
        ]
    )
    cli = json.loads(capsys.readouterr().out)
    with ViewerBackend(
        preset_path=str(tmp_path / "preset.json"),
        root_dir=str(tmp_path),
        names=["source", "target"],
    ) as backend:
        server = Flask("workbench-path-test")
        register_api(type("Dash", (), {"server": server})(), backend)
        client = server.test_client()
        scene = backend.create_scene(structure="source")
        target_scene = backend.create_scene(structure="target")
        payload = {
            "scene_id": scene["id"],
            "structure_id": "source",
            "expected_revision": 1,
            "target_scene_id": target_scene["id"],
            "target_structure_id": "target",
            "target_revision": 1,
            "capability": "interpolate_crystal",
            "parameters": opts,
        }
        handle = client.post("/api/v2/science/jobs", json=payload)
        assert handle.status_code == 202, handle.get_json()
        path = "/api/v2/science/jobs/" + handle.get_json()["job_id"]
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            job = client.get(path).get_json()
            if job["status"] != "running":
                break
            time.sleep(0.02)
        assert job["status"] == "ready", job
        other = job["result"]
        assert cli["data"] == other["data"] and cli["files"] == other["files"]
        api = client.get(
            "/api/v2/science/artifacts/" + other["artifact_id"] + "/export"
        )
        assert api.status_code == 200
        with (
            ZipFile(BytesIO(api.data)) as downloaded,
            ZipFile(tmp_path / "cli.zip") as offline,
        ):
            assert downloaded.read("path.extxyz") == offline.read("path.extxyz")
        api.close()
