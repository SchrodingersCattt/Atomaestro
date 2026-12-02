"""Golden scientific field and file-level round trips using MolCrysKit's public records."""

from hashlib import sha256
from pathlib import Path

import numpy as np
import pytest

from mat_viewer.effects import EffectSession
from mat_viewer.effects.errors import ValidationError
from mat_viewer.operations.scientific_warnings import capture_scientific_warnings
from mat_viewer.structure.cif_parse import load_cif
from mat_viewer.workbench.artifacts import (
    decode_structure_record,
    encode_structure_record,
)
from mat_viewer.workbench.native_io import read_native
from mat_viewer.workbench.service import ScientificWorkbench, import_file


FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "scientific_io.cif"
pytestmark = pytest.mark.filterwarnings(
    "ignore:Structure contains disorder:UserWarning"
)


@pytest.fixture
def source(tmp_path):
    with capture_scientific_warnings():
        crystal = load_cif(FIXTURE).crystal
    session = EffectSession()
    ref = session.register(
        crystal,
        structure_id="original",
        frame_ref="7",
        provenance={
            "source_format": "cif",
            "source_sha256": sha256(FIXTURE.read_bytes()).hexdigest(),
        },
    )
    return ScientificWorkbench(session, tmp_path / "store"), ref


def labels(report):
    return {row["field"]: row["status"] for row in report["data"]["fields"]}


@pytest.mark.parametrize("fmt", ["native", "cif", "extxyz", "poscar", "xyz"])
def test_preflight_and_the_exported_bytes_agree(source, fmt):
    board, ref = source
    before = board.session.fingerprint(ref)
    preflight = board.run("scientific_io", ref, {"format": fmt})
    export = board.run("scientific_io", ref, {"format": fmt, "mode": "export"})
    assert preflight["status"] == export["status"] == "reported"
    assert preflight["data"]["projection_member"] is None
    assert preflight["data"]["fields"] == export["data"]["fields"]
    assert export["data"]["source"]["isotopic_sites"] == 2
    assert export["data"]["source"]["explicit_formal_charges"] == 6
    assert export["data"]["source"]["partial_sites"] == 4
    assert export["data"]["source"]["anisotropic_sites"] == 2
    fields = labels(export)
    assert fields["positions"] == fields["elements"] == "preserved"
    if fmt in {"native", "extxyz", "cif"}:
        for field in (
            "refined_occupancies",
            "disorder_groups",
            "isotopes",
            "formal_charges_and_known_mask",
            "anisotropic_adp",
            "bonds_with_images_and_roles",
            "site_ids",
        ):
            assert fields[field] == "preserved", (fmt, field, fields[field])
    else:
        assert (
            fields["isotopes"]
            == fields["formal_charges_and_known_mask"]
            == fields["site_ids"]
            == "lost"
        )
        assert fields["bonds_with_images_and_roles"] == "lost"
    assert fields["cell_metric"] == ("lost" if fmt == "xyz" else "preserved")
    assert fields["periodic_flags"] == ("changed" if fmt == "xyz" else "preserved")
    member = export["data"]["projection_member"]
    content = board.artifacts.member(export, member)
    assert sha256(content).hexdigest() == export["files"][member]["sha256"]
    if fmt == "native":
        assert export["data"]["outcome"] == "preserved"
    assert (
        board.session.fingerprint(ref) == before and board.session.counters.commits == 0
    )


def test_explicit_asu_expands_to_eight_sites_and_reports_adp_loss(source):
    from molcrys_kit.io import read_mol_crystal

    board, ref = source
    report = board.run(
        "scientific_io",
        ref,
        {"format": "cif", "representation": "asu", "mode": "export"},
    )
    assert report["status"] == "reported", report["data"]
    assert labels(report)["anisotropic_adp"] == "changed"
    cif = board.artifacts.member(report, report["data"]["projection_member"]).decode()
    with capture_scientific_warnings():
        expanded = read_mol_crystal(cif_text=cif)
    assert len(expanded.metadata["crystal_symmetry"].operations) == 2
    assert len(expanded.get_site_records()) == 8
    assert sorted(s.occupancy for s in expanded.get_site_records()) == [
        0.35,
        0.35,
        0.65,
        0.65,
        1,
        1,
        1,
        1,
    ]
    for pos in ("poscar", "xyz", "cif"):
        strict = board.run(
            "scientific_io", ref, {"format": pos, "strict": True, "mode": "export"}
        )
        assert (
            strict["status"] == "rejected"
            and strict["data"]["reason"]
            and not strict["files"]
        )
        assert "member" not in strict["inputs"][0]


def test_new_session_restores_native_ids_chemistry_adps_and_periodic_bonds(
    source, tmp_path
):
    board, ref = source
    archive = board.run("composition", ref)
    original = board.session.checkout(ref)
    operand = archive["inputs"][0]
    content = board.artifacts.member(archive, operand["member"])
    path = tmp_path / "scientific.native.json"
    path.write_bytes(content)
    fresh = EffectSession()
    revived_ref = import_file(fresh, path)
    revived = fresh.checkout(revived_ref)
    assert revived_ref.frame_ref == "7"
    assert fresh.fingerprint(revived_ref) == board.session.fingerprint(ref)
    assert original.get_bond_records() == revived.get_bond_records()
    assert original.chemistry == revived.chemistry
    assert len(revived.metadata["crystal_symmetry"].operations) == 2
    from mat_viewer.agent import load_structure
    from mat_viewer.tui.loader_adapter import load_for_tui
    from mat_viewer.tui.operate_command import terminal_source
    from mat_viewer.tui.controller import TerminalViewController

    view = load_structure(path)
    assert (
        view.input_format == "native"
        and view.frames[0].bundle.crystal.chemistry == original.chemistry
    )
    tui = TerminalViewController(load_for_tui(str(path)))
    terminal, terminal_ref = terminal_source(tui.crystal)
    assert terminal_ref.frame_ref == "7" and terminal.fingerprint(
        terminal_ref
    ) == fresh.fingerprint(revived_ref)
    for a, b in zip(original.get_site_records(), revived.get_site_records()):
        assert a == b
        site = fresh.snapshot(revived_ref).site(a.site_id).to_dict()
        assert site["formal_charge_known"] is (a.formal_charge is not None)
        if a.label == "C13":
            assert (site["isotope"], site["formal_charge"]) == (13, 0)
            np.testing.assert_allclose(site["u_cart_A2"], a.u_cart_A2)
    changed = decode_structure_record(content)
    changed["crystal"]["crystal"]["molecules"][0]["positions"][0][0] += 0.2
    with pytest.raises(ValidationError, match="sealed fingerprint"):
        read_native(encode_structure_record(changed))


def test_ase_source_handles_mck_extxyz_graph_and_unboxed_xyz(source, tmp_path):
    from ase.io import write
    from ase import Atoms

    board, ref = source
    artifact = board.run("scientific_io", ref, {"format": "extxyz", "mode": "export"})
    path = tmp_path / "fields.extxyz"
    path.write_bytes(board.artifacts.member(artifact, "structure.extxyz"))
    unique = EffectSession()
    disk_ref = import_file(unique, path)
    disk = unique.checkout(disk_ref)
    original = board.session.checkout(ref)
    assert [
        (r.site_id, r.isotope, r.formal_charge) for r in disk.get_site_records()
    ] == [(r.site_id, r.isotope, r.formal_charge) for r in original.get_site_records()]
    assert [
        (b.left_global_index, b.right_global_index, b.right_image_shift, b.role)
        for b in disk.get_bond_records()
    ] == [
        (b.left_global_index, b.right_global_index, b.right_image_shift, b.role)
        for b in original.get_bond_records()
    ]
    xyz = tmp_path / "finite.xyz"
    atoms = Atoms("CO", positions=[[-8.5, 1, 3], [-7.35, 1, 3]])
    write(xyz, atoms, format="xyz")
    finite = import_file(unique, xyz)
    real = unique.checkout(finite)
    assert not any(real.pbc) and not np.any(real.lattice)
    np.testing.assert_allclose(
        [r.cartesian_position_A for r in real.get_site_records()], atoms.positions
    )
    fin_board = ScientificWorkbench(unique, tmp_path / "finite-store")
    refused = fin_board.run(
        "scientific_io", finite, {"format": "poscar", "mode": "export"}
    )
    assert refused["status"] == "rejected" and "full-rank" in refused["data"]["reason"]
    assert not refused["files"] and not refused["structures"]
    from mat_viewer.effects.materialize import loaded_crystal_from_crystal

    shown = loaded_crystal_from_crystal(real, name="finite")
    np.testing.assert_allclose(shown.crystal.to_ase().positions, atoms.positions)
    assert shown.scene["synthetic_cell"] and not any(shown.crystal.pbc)


def test_pymatgen_registered_properties_and_anonymous_client_share_scientific_bytes(
    tmp_path,
):
    from molcrys_kit.structures import MolecularCrystal
    from pymatgen.core import Element, Lattice, Species, Structure

    source = MolecularCrystal.from_pymatgen(
        Structure(
            Lattice.cubic(12),
            [Species("C", 0), Element("O")],
            [[0.02, 0.3, 0.3], [0.93, 0.3, 0.3]],
        )
    )
    props = {"site": {"scalars": [3.5, -1.0]}}
    a, b = EffectSession(), EffectSession()
    for session, name in [(a, "local"), (b, "uploaded")]:
        session.register(
            source,
            structure_id=name,
            properties=props,
            provenance={
                "source_format": "pymatgen",
                "path": name,
                "viewer_bundle": name,
            },
        )
    results = []
    for session, name in [(a, "local"), (b, "uploaded")]:
        board = ScientificWorkbench(session, tmp_path / name)
        result = board.run(
            "scientific_io",
            session.current_ref(name),
            {"format": "native", "mode": "export"},
        )
        assert result["data"]["outcome"] == "preserved"
        content = board.artifacts.member(result, result["inputs"][0]["member"])
        crystal, restored, _ = read_native(
            content, expected_fingerprint=result["inputs"][0]["fingerprint"]
        )
        assert restored["site"]["scalars"] == [3.5, -1.0]
        assert [site.formal_charge for site in crystal.get_site_records()] == [0, None]
        results.append(content)
    assert results[0] == results[1]


def test_rest_and_cli_export_identical_projection_and_native_operand(tmp_path, capsys):
    from flask import Flask
    import json
    import time
    from zipfile import ZipFile
    from mat_viewer.api import register_api
    from mat_viewer.app import ViewerBackend
    from mat_viewer.cli import main

    package = tmp_path / "cli.zip"
    main(
        [
            "science",
            "scientific_io",
            str(FIXTURE),
            "--params-json",
            '{"mode":"export","format":"poscar"}',
            "-o",
            str(package),
            "--json",
        ]
    )
    cli = json.loads(capsys.readouterr().out)
    local = tmp_path / ".local"
    local.mkdir()
    (local / "catalog.local.json").write_text(
        json.dumps({"structures": {"x": {"cif_path": str(FIXTURE)}}}), encoding="utf-8"
    )
    with ViewerBackend(
        preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path), names=["x"]
    ) as backend:
        server = Flask("scientific-io")
        register_api(type("Dash", (), {"server": server})(), backend)
        client = server.test_client()
        packet = {
            "scene_id": backend.active_scene_id(),
            "structure_id": "x",
            "expected_revision": 1,
            "capability": "scientific_io",
            "parameters": {"mode": "export", "format": "poscar"},
        }
        response = client.post("/api/v2/science/jobs", json=packet)
        assert response.status_code == 202, response.get_json()
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            job = client.get(
                "/api/v2/science/jobs/" + response.get_json()["job_id"]
            ).get_json()
            if job["status"] != "running":
                break
            time.sleep(0.01)
        assert job["status"] == "ready", job
        remote = job["result"]
        assert remote["data"]["fields"] == cli["data"]["fields"]
        with ZipFile(package) as archive:
            for key in ("projection_member", "native_member"):
                member = remote["data"][key]
                got = client.get(
                    "/api/v2/science/artifacts/"
                    + remote["artifact_id"]
                    + "/members/"
                    + member
                )
                assert got.data == archive.read(cli["data"][key])
            backend._upload_sync_mode = True
            uploaded = backend.add_uploaded_file_bytes(
                archive.read(cli["data"]["native_member"]), "restored.native.json"
            )
            scene = next(
                item
                for item in backend.scene_options()
                if item["structure_name"] == uploaded.name
            )
            live = backend.scientific_scene_ref(scene["id"])
            assert live.id == uploaded.name
            assert uploaded.scene["input_format"] == "native"
            assert (
                backend.effect_session().fingerprint(live)
                == remote["inputs"][0]["fingerprint"]
            )
        assert backend.effect_session().counters.commits == 0


def test_native_checksum_is_stable_across_multiple_missing_adp_arrays(tmp_path):
    board = ScientificWorkbench(EffectSession(), tmp_path / "artifacts")
    ref = import_file(
        board.session, FIXTURE.parent / "structures" / "synthetic_nacl.cif"
    )
    manifest = board.run(
        "scientific_io", ref, {"format": "native", "mode": "export", "strict": True}
    )
    assert manifest["data"]["outcome"] == "preserved", manifest["data"]
    content = board.artifacts.member(manifest, manifest["data"]["native_member"])
    crystal, _, _ = read_native(
        content, expected_fingerprint=manifest["inputs"][0]["fingerprint"]
    )
    assert len(crystal.get_site_records()) == 8


def test_renumbered_ids_and_redundant_nonperiodic_cell_are_distinguished(tmp_path):
    from ase import Atoms
    from ase.io import write
    from mat_viewer.workbench.contracts import Inputs
    from mat_viewer.workbench.io_fidelity import fidelity

    path = tmp_path / "plane.extxyz"
    atoms = Atoms(
        "CO",
        positions=[[0.3, 0.4, 1.1], [1.55, 0.4, 1.1]],
        cell=[[5.0, 0.0, 0.0], [0.0, 4.0, 0.0], [5.0, 4.0, 0.0]],
        pbc=[True, True, False],
    )
    atoms.new_array("mck_atom_id", np.array(["s0", "s1"]))
    write(path, atoms)
    session = EffectSession()
    ref = import_file(session, path)
    src = session.checkout(ref)
    np.testing.assert_array_equal(src.lattice, atoms.cell)
    assert tuple(src.pbc) == (True, True, False)
    restored = src.copy()
    restored.molecules[0].arrays["mck_atom_id"][:] = ["s1", "s0"]
    fields = {
        r.field: r.status
        for r in fidelity(Inputs(src, session.snapshot(ref)), restored, "extxyz")
    }
    assert fields["positions"] == "preserved" and fields["site_ids"] == "changed"
