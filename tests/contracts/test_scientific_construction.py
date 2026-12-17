"""End-to-end construction against the installed public MolCrysKit adapters."""

import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pytest

from mat_viewer.effects import EffectSession
from mat_viewer.workbench.registry import capabilities
from mat_viewer.workbench.service import ScientificWorkbench, import_file


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
REGION = {"shape": {"kind": "sphere", "radius": 2.0}, "center_frac": [0.97, 0.2, 0.15]}
SURFACE = {
    "miller": [0, 0, 1],
    "layers": 2,
    "vacuum": 8.0,
    "selection": "all",
    "mol_charge_map": {"H2O": 0, "N2": 0},
}


@pytest.fixture
def workbench(tmp_path):
    session = EffectSession()
    ref = import_file(session, FIXTURES / "scientific_construction.cif")
    return ScientificWorkbench(session, tmp_path / "artifacts"), ref


def test_cut_compare_commit_export_and_undo(workbench):
    from molcrys_kit.operations import generate_slabs_with_terminations

    board, ref = workbench
    session = board.session
    before = session.snapshot(ref)
    cut = board.run("carve_void", ref, {**REGION, "target_spec": {"H2O_1": 1}})
    assert cut["status"] == "constructed"
    assert [r["site_count"] for r in cut["data"]["members"]] == [5, 3]
    assert [r["molecule_count"] for r in cut["data"]["members"]] == [2, 1]
    previews = [board.preview(cut["artifact_id"], i) for i in range(2)]
    parents = [{row["source_site_id"] for row in m.mappings} for m in previews]
    assert not parents[0] & parents[1]
    assert parents[0] | parents[1] == {s.site_id for s in before.sites}
    assert session.current_ref(ref.id) == ref
    session.cancel(previews[1].candidate_id)
    remainder = session.commit_candidate(
        previews[0].candidate_id, expected_revision=1
    ).output_ref
    slab = board.run("surface_terminations", remainder, SURFACE)
    direct = generate_slabs_with_terminations(
        session.checkout(remainder),
        (0, 0, 1),
        layers=2,
        min_vacuum_size=8.0,
        term_selection="all",
        mol_charge_map=SURFACE["mol_charge_map"],
    )
    assert len(slab["structures"]) == len(direct) == 2
    assert (
        len({row["evidence"]["topo_signature"] for row in slab["data"]["members"]}) == 2
    )
    for row, (expected, info) in zip(slab["data"]["members"], direct):
        assert row["integrity"]["passed"]
        assert row["evidence"]["complete_source_molecules"]
        assert row["evidence"]["shift"] == pytest.approx(info.shift)
        assert row["site_count"] == len(expected.get_site_records()) == 10
    choice = board.preview(slab["artifact_id"], 1)
    assert session.current_ref(ref.id) == remainder
    output = session.commit_candidate(
        choice.candidate_id, expected_revision=remainder.revision
    ).output_ref
    assert output.revision == 3
    crystal = session.checkout(output)
    np.testing.assert_allclose(crystal.lattice, direct[1][0].lattice)
    np.testing.assert_allclose(
        crystal.to_ase().positions, direct[1][0].to_ase().positions
    )
    with ZipFile(board.artifacts.path(slab["artifact_id"])) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert "data_" in archive.read(manifest["structures"][1]["cif"]).decode()
        assert (
            manifest["inputs"][0]["fingerprint"]
            == session.snapshot(remainder).fingerprint
        )
    assert session.undo(ref.id) == remainder
    assert session.snapshot(ref) == before


@pytest.mark.filterwarnings(
    "ignore:Setting the shape on a NumPy array has been deprecated:DeprecationWarning"
)
def test_nanocluster_keeps_each_boundary_molecule_and_images(workbench):
    from molcrys_kit.operations import ImplicitShape, carve_nanocluster

    board, ref = workbench
    params = {
        "shape": {"kind": "box", "size": [26.0, 10.0, 10.0]},
        "center_frac": [0.97, 0.2, 0.15],
        "vacuum": 3.0,
    }
    result = board.run("carve_nanocluster", ref, params)
    preview = board.preview(result["artifact_id"], 0)
    crystal = board.session.checkout_candidate(preview.candidate_id)
    with pytest.warns(UserWarning, match="Molecule-level"):
        direct = carve_nanocluster(
            board.session.checkout(ref),
            ImplicitShape.box([26.0, 10.0, 10.0]),
            center_frac=params["center_frac"],
            vacuum=3.0,
        )
    # Compare site coordinates directly; the direct MCK object can retain
    # finite-chemistry IDs that its independent ASE encoder rejects.
    np.testing.assert_allclose(
        [site.cartesian_position_A for site in crystal.get_site_records()],
        [site.cartesian_position_A for site in direct.get_site_records()],
    )
    np.testing.assert_allclose(crystal.lattice, direct.lattice)
    assert not any(crystal.pbc)
    assert result["data"]["members"][0]["evidence"]["complete_source_molecules"]
    assert result["warnings"] and "stoichiometry" in str(result["warnings"])
    assert len({m["output_site_id"] for m in preview.mappings}) == preview.n_sites
    assert len({m["source_site_id"] for m in preview.mappings}) < preview.n_sites
    assert any(any(m["image"]) for m in preview.mappings)


def test_cluster_retains_xyz_sidecar_source_and_freeze(workbench):
    board, ref = workbench
    seed = board.session.snapshot(ref).sites[0].site_id
    result = board.run("carve_cluster", ref, {"seed_site_id": seed})
    assert result["status"] == "constructed"
    with ZipFile(board.artifacts.path(result["artifact_id"])) as archive:
        assert archive.read("cluster.xyz").splitlines()[0] == b"3"
        provenance = json.loads(archive.read("cluster.json"))
        assert provenance["seed_global_indices"] == [0]
        assert provenance["kept_global_indices"] == [0, 1, 2]
        assert (
            archive.read("convention.txt").decode().strip()
            == provenance["convention_reference"]
        )
    snapshot = board.session.candidate_snapshot(
        board.preview(result["artifact_id"], 0).candidate_id
    )["snapshot"]
    assert snapshot["pbc"] == [False] * 3
    assert {s["site_id"] for s in snapshot["sites"]} == {
        s.site_id for s in board.session.snapshot(ref).sites[:3]
    }


def test_coordinate_edits_keep_source_bonds_and_stable_selections(workbench):
    board, ref = workbench
    original = board.session.snapshot(ref)
    result = board.run(
        "reorient_crystal", ref, {"direction": [1, 0, 0], "target_axis": "z"}
    )
    rotated = board.session.candidate_snapshot(
        board.preview(result["artifact_id"], 0).candidate_id
    )["snapshot"]
    rotation = np.asarray(result["data"]["members"][0]["evidence"]["rotation_matrix"])
    pairs = {(b["left_site_id"], b["right_site_id"]): b for b in rotated["bonds"]}
    for bond in original.bonds:
        row = pairs[bond.left_site_id, bond.right_site_id]
        assert row["role"] == bond.role
        np.testing.assert_allclose(
            row["vector_A"], np.asarray(bond.vector_A) @ rotation, atol=1e-8
        )
    changed = board.run(
        "transform_cell",
        ref,
        {"matrix": [[1.1, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]},
    )
    audit = changed["data"]["members"][0]["integrity"]
    assert audit["passed"] and audit["checks"]["topology"]
    assert board.session.current_ref(ref.id) == ref


def test_vacancy_and_replacement_map_the_correct_parent(workbench):
    board, ref = workbench
    by_label = {s.label: s for s in board.session.snapshot(ref).sites}
    vacancy = board.run(
        "generate_vacancy",
        ref,
        {"species": {"H2O_1": 1}, "seed_site_id": by_label["O1"].site_id},
    )
    assert vacancy["data"]["members"][1]["site_count"] == 3
    replaced = board.run(
        "replace_molecule",
        ref,
        {"site_id": by_label["N1"].site_id, "target_site_id": by_label["O2"].site_id},
        target_ref=ref,
    )
    evidence = replaced["data"]["members"][0]["evidence"]
    assert evidence["deleted_source_site_ids"] == [
        by_label["N1"].site_id,
        by_label["N2"].site_id,
    ]
    preview = board.preview(replaced["artifact_id"], 0)
    assert sum(x["source_site_id"] is None for x in preview.mappings) == 3
    assert {r["target_site_id"] for r in evidence["replacement_mapping"]} == {
        by_label[k].site_id for k in ("O2", "H21", "H22")
    }


@pytest.mark.filterwarnings("ignore:Structure contains disorder:UserWarning")
@pytest.mark.filterwarnings(
    "ignore:Setting the shape on a NumPy array has been deprecated:DeprecationWarning"
)
def test_mixed_realization_cells_replay_the_selected_upstream_replicas(tmp_path):
    from molcrys_kit.operations import assemble_replica_supercell

    session = EffectSession()
    parent = import_file(session, FIXTURES / "synthetic_disordered_cation.cif")
    board = ScientificWorkbench(session, tmp_path / "artifacts")
    siblings = session.preview_disorder_candidates(parent, method="enumerate", count=2)[
        "candidates"
    ]
    archive = board.run("disorder_candidates", parent, {"method": "enumerate", "count": 2})
    assert archive["data"]["actual_count"] == archive["data"]["unique_count"] == 2
    for index, (row, live) in enumerate(zip(archive["data"]["members"], siblings)):
        evidence = row["evidence"]
        assert evidence["realization_id"] == live["realization_id"]
        assert evidence["kept_site_ids"] == live["kept_site_ids"]
        assert board.preview(archive["artifact_id"], index).fingerprint == live["fingerprint"]
    assert session.current_ref(parent.id) == parent
    ordered = [s["realization_id"] for s in reversed(siblings)]
    params = {"scaling": [2, 1, 1], "count": 2, "realization_ids": ordered}
    result = board.run("assemble_replica_supercell", parent, params)
    assert result["status"] == "constructed"
    evidence = result["data"]["members"][0]["evidence"]
    assert evidence["realization_ids"] == ordered
    assert [r["translation"] for r in evidence["cells"]] == [[0, 0, 0], [1, 0, 0]]
    direct = assemble_replica_supercell(
        [session.checkout_candidate(s["candidate_id"]) for s in siblings],
        (2, 1, 1),
        [1, 0],
    )
    choice = board.preview(result["artifact_id"], 0)
    crystal = session.checkout_candidate(choice.candidate_id)
    np.testing.assert_allclose(crystal.to_ase().positions, direct.to_ase().positions)
    for cell, row in zip(([0, 0, 0], [1, 0, 0]), reversed(siblings)):
        assert {
            x["source_site_id"] for x in choice.mappings if x["image"] == cell
        } == set(row["kept_site_ids"])
    bad = board.run(
        "assemble_replica_supercell",
        parent,
        {**params, "realization_ids": [ordered[0], "old"]},
    )
    assert bad["status"] == "rejected" and not bad["structures"]
    assert session.current_ref(parent.id) == parent


@pytest.mark.parametrize(
    "name,params",
    [
        ("carve_nanocluster", {"shape": {"kind": "sphere", "radius": 1e6}}),
        ("carve_cluster", {"seed_site_id": "absent"}),
        ("surface_terminations", {**SURFACE, "max_members": 1}),
        ("transform_cell", {"matrix": [[0.0, 0.0, 0.0]] * 3}),
    ],
)
def test_refusals_produce_no_revision_or_partial_set(workbench, name, params):
    board, ref = workbench
    result = board.run(name, ref, params)
    assert result["status"] == "rejected"
    assert result["data"]["refusal"]["type"]
    assert not result["structures"] and board.session.current_ref(ref.id) == ref
    assert capabilities()[name].describe()["data_schema"]["properties"]["members"]
