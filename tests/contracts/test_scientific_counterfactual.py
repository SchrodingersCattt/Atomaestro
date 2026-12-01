"""CF0 construction, upstream refusals and source-linked comparison."""

import json
import time
from pathlib import Path

import numpy as np
import pytest
from ase import Atoms
from molcrys_kit.operations.chemical_edit import (
    ChemicalAtomMapping,
    ChemicalEdit,
    CrystalEditSpec,
    CrystalInventory,
    PlacementPolicy,
    apply_chemical_edit,
    write_cf0,
)
from molcrys_kit.structures.crystal import MolecularCrystal

from mat_viewer.effects import EffectSession
from mat_viewer.workbench.service import ScientificWorkbench, import_file


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.fixture
def example(tmp_path):
    session = EffectSession()
    source = import_file(session, FIXTURES / "scientific_cf0_parent.cif")
    target = import_file(session, FIXTURES / "scientific_cf0_replacement.cif")
    p, t = (
        {s.label: s.site_id for s in session.snapshot(ref).sites}
        for ref in (source, target)
    )
    opts = {
        "inventory": [
            {"site": p["OW2"], "role": "spectator", "charge": 0},
            {"site": p["OW1"], "role": "donor", "charge": 0},
        ],
        "source_site": p["OW1"],
        "replacement_site": t["N1"],
        "source_formula": "H2O",
        "source_charge": 0,
        "target_charge": 0,
        "scope": "role",
        "role": "donor",
        "placement": {
            "source_anchor": p["OW1"],
            "target_anchor": t["N1"],
            "samples": 4,
        },
        "mapping": {p["HW1"]: t["H1"], p["HW2"]: t["H2"]},
        "seed": 7,
    }
    return (
        ScientificWorkbench(session, tmp_path / "results"),
        source,
        target,
        opts,
        p,
        t,
    )


def test_cf0_matches_public_writer_and_parents_are_unchanged(example, tmp_path):
    board, parent, target, opts, p, _ = example
    before = board.session.fingerprint(parent)
    target_before = board.session.fingerprint(target)
    result = board.run("apply_chemical_edit", parent, opts, target_ref=target)
    assert result["status"] == "constructed"
    data = result["data"]
    assert data["outcome"] == "CONSTRUCTED"
    assert data["inventory"]["roles"] == ["donor", "spectator"]
    assert data["inventory"]["charges"] == [0, 0]
    # Construct the same request independently using public MCK types.
    source = board.session.checkout(parent)
    other = board.session.checkout(target)
    reference = apply_chemical_edit(
        source,
        CrystalInventory(("donor", "spectator"), (0, 0)),
        CrystalEditSpec(
            ChemicalEdit(
                other.molecules[0],
                "H2O",
                0,
                0,
                PlacementPolicy(0, 0, samples=4),
                ChemicalAtomMapping(((1, 1), (2, 2))),
            ),
            role="donor",
        ),
        seed=7,
    )
    files = write_cf0(reference, tmp_path / "reference")
    assert reference.status.value == data["outcome"]
    assert reference.provenance == data["provenance"]
    for ref_file in files.values():
        assert (
            board.artifacts.member(result, "cf0/" + ref_file.name)
            == ref_file.read_bytes()
        )
    assert board.session.fingerprint(parent) == before
    assert board.session.fingerprint(target) == target_before
    assert board.session.revisions(parent.id) == [parent]
    assert set(data["parent_mapping"]) == set(p.values()) - {p["OW1"]}
    candidate = board.preview(result["artifact_id"], 0)
    preview_diff = board.run(
        "compare_structures",
        parent,
        target_ref=parent,
        target_candidate_id=candidate.candidate_id,
    )
    assert preview_diff["inputs"][1]["input_kind"] == "candidate"
    assert board.session.revisions(parent.id) == [parent]
    np.testing.assert_allclose(
        board.session.checkout_candidate(candidate.candidate_id).to_ase().positions,
        reference.crystal.to_ase().positions,
    )
    committed = board.session.commit_candidate(
        candidate.candidate_id, expected_revision=1
    )
    diff = board.run("compare_structures", parent, target_ref=committed.output_ref)
    assert diff["status"] == "reported"
    evidence = diff["data"]
    assert preview_diff["data"] == evidence
    assert evidence["mapping_method"] == "cf0_lineage"
    assert evidence["composition_delta"] == {"N": 1, "H": 1, "O": -1}
    assert evidence["unmatched_source"] == [p["OW1"]]
    assert len(evidence["unmatched_target"]) == 2
    assert len(evidence["bonds"]["removed"]) == 2
    assert len(evidence["bonds"]["added"]) == 3
    removed = evidence["contacts"]["removed"]
    assert len(removed) == 1 and removed[0]["kind"] == "hydrogen_bond"
    assert removed[0]["image"] == [1, 0, 0]
    assert evidence["contacts"]["added"] == []
    assert board.session.current_ref(parent.id) == committed.output_ref
    assert board.session.undo(parent.id) == parent


@pytest.mark.parametrize("scope", ["sites", "orbit"])
def test_cf0_scoped_selection_uses_site_ids(example, scope):
    board, parent, target, opts, p, _ = example
    for row in opts["inventory"]:
        row["orbit"] = row["role"]
    opts.update(scope=scope, role=None, sites=[p["HW2"]])
    data = board.run("apply_chemical_edit", parent, opts, target_ref=target)["data"]
    assert data["outcome"] == "CONSTRUCTED"
    assert data["provenance"]["selected_sites"] == [0]


@pytest.mark.parametrize(
    "change,outcome",
    [
        ("wrong_role", "INCOMPATIBLE"),
        ("clash", "CLASH"),
        ("wrong_charge", "INCOMPATIBLE"),
        ("wrong_formula", "INCOMPATIBLE"),
        ("changed_identity", "INCOMPATIBLE"),
        ("duplicate_role", "INCOMPATIBLE"),
    ],
)
def test_cf0_refusals_are_portable_without_geometry(example, change, outcome):
    board, parent, target, opts, p, t = example
    if change == "wrong_role":
        opts["role"] = "absent"
    elif change == "clash":
        opts["placement"].update(clash_scale=5.0, samples=1)
    elif change == "wrong_charge":
        opts["expected_charge"] = 9
    elif change == "wrong_formula":
        opts["source_formula"] = "Li"
    elif change == "duplicate_role":
        opts["inventory"] = opts["inventory"][:1] * 2
    else:
        opts["mapping"] = {p["OW1"]: t["N1"]}
    record = board.run("apply_chemical_edit", parent, opts, target_ref=target)
    assert record["status"] == "rejected"
    assert record["data"]["outcome"] == outcome
    assert record["structures"] == []
    assert record["data"]["reason"]
    only = list(record["files"])
    assert len(only) == 1 and only[0].endswith(".json")
    if outcome == "CLASH":
        assert record["data"]["provenance"]["clashes"]
    assert board.session.revisions(parent.id) == [parent]


def test_cross_stoichiometry_transfer_retains_typed_refusal_and_named_vacancy(example):
    board, parent, target, opts, p, t = example
    options = {
        "template_inventory": opts["inventory"],
        "composition_inventory": [{"site": t["N1"], "role": "donor", "charge": 0}],
        "role_placements": {
            "donor": {
                "template_site": p["OW1"],
                "composition_site": t["N1"],
                "placement": opts["placement"],
                "mapping": opts["mapping"],
            }
        },
        "site_mapping": {t["N1"]: p["OW1"]},
        "seed": 7,
    }
    refusal = board.run("transfer_packing", parent, options, target_ref=target)
    assert (
        refusal["data"]["provenance"]["refusal_code"] == "STOICHIOMETRY_POLICY_REQUIRED"
    )
    assert refusal["structures"] == []
    options["stoichiometry"] = {"vacant_template_sites": [p["OW2"]]}
    success = board.run("transfer_packing", parent, options, target_ref=target)
    assert success["status"] == "constructed"
    record = json.loads(board.artifacts.member(success, "cf0/provenance.json"))
    assert record["vacant_sites"] == [1]
    assert record["site_mapping"] == [[0, 0]]
    assert record["formula"] == {"H": 3, "N": 1}
    assert record["inventory_comparison"]["stoichiometry_change"]
    assert set(success["data"]["parent_mapping"]) == {p["HW1"], p["HW2"]}


def test_packing_preserves_composition_complete_addition_in_declared_image(example):
    board, template, comp, opts, p, t = example
    # Now template = ammonia (1), composition = water dimer (2). Insert the spectator.
    options = {
        "template_inventory": [{"site": t["N1"], "role": "donor", "charge": 0}],
        "composition_inventory": opts["inventory"],
        "role_placements": {
            "donor": {
                "template_site": t["N1"],
                "composition_site": p["OW1"],
                "placement": {
                    "source_anchor": t["N1"],
                    "target_anchor": p["OW1"],
                    "samples": 1,
                },
                "mapping": {t["H1"]: p["HW1"]},
            },
            "spectator": {
                "composition_site": p["OW2"],
                "placement": {
                    "source_anchor": "com",
                    "target_anchor": p["OW2"],
                    "samples": 1,
                },
            },
        },
        "site_mapping": {p["OW1"]: t["N1"]},
        "seed": 12,
        "stoichiometry": {
            "insertions": [
                {"composition_site": p["OW2"], "fractional_anchor": [1.1, 0.1, 0.1]}
            ]
        },
    }
    result = board.run("transfer_packing", comp, options, target_ref=template)
    assert result["status"] == "constructed"
    assert result["data"]["provenance"]["insertions"][0]["fractional_anchor"] == [
        1.1,
        0.1,
        0.1,
    ]
    assert result["data"]["provenance"]["formula"] == {"H": 4, "O": 2}


def test_inventory_and_explicit_partial_correspondence(example):
    board, parent, target, _, p, t = example
    info = board.run("structure_inventory", parent)["data"]["molecules"]
    assert [row["formula"] for row in info] == ["H2O", "H2O"]
    assert [s["site_id"] for s in info[1]["sites"]] == [p["OW2"], p["HW3"], p["HW4"]]
    indeterminate = board.run("compare_structures", parent, target_ref=target)
    assert indeterminate["status"] == "indeterminate"
    bad_map = {p["HW1"]: t["H1"], p["HW2"]: t["H1"]}
    assert (
        board.run(
            "compare_structures", parent, {"site_map": bad_map}, target_ref=target
        )["status"]
        == "indeterminate"
    )
    good = board.run(
        "compare_structures",
        parent,
        {"site_map": {p["HW1"]: t["H1"]}},
        target_ref=target,
    )["data"]
    assert good["mapping_method"] == "explicit"
    assert len(good["unmatched_source"]) == 5 and len(good["unmatched_target"]) == 3


def test_compare_proper_skew_minimum_image_and_cell_policy(tmp_path):
    from ase.geometry import find_mic

    session = EffectSession()
    board = ScientificWorkbench(session, tmp_path)
    lattice = np.array([[9.0, 0, 0], [8.5, 3.0, 0], [0, 0, 10.0]])

    def register(name, frac, cell):
        crystal = MolecularCrystal.from_ase(
            Atoms("He", scaled_positions=[frac], cell=cell, pbc=True)
        )
        return session.register(crystal, structure_id=name)

    parent = register("parent", [0.01, 0.02, 0.3], lattice)
    same = register("same", [0.50, 0.51, 0.3], lattice)
    other = register("other", [0.50, 0.51, 0.3], lattice * 1.1)
    params = {"match": "unique_graph", "include_interactions": False}
    d = board.run("compare_structures", parent, params, target_ref=same)["data"]
    delta = np.array([0.49, 0.49, 0]) @ lattice
    expected, length = find_mic(delta, lattice, pbc=True)
    assert d["mapping_method"] == "molcryskit_unique_graph"
    assert d["displacements"][0]["vector_A"] == pytest.approx(expected)
    assert d["displacements"][0]["distance_A"] == pytest.approx(length)
    incompatible = board.run("compare_structures", parent, params, target_ref=other)[
        "data"
    ]
    assert incompatible["bonds"]["status"] == "incomparable"
    assert incompatible["displacements"] == []
    params["cell_policy"] = "fractional_source_basis"
    affine = board.run("compare_structures", parent, params, target_ref=other)["data"]
    assert affine["displacements"][0]["distance_A"] == pytest.approx(length)
    np.testing.assert_allclose(
        delta + np.array(affine["displacements"][0]["target_image"]) @ lattice, expected
    )


def test_automorphic_graph_is_explicitly_indeterminate(example):
    board, _, ref, _, _, _ = example
    shifted = board.session.checkout(ref)
    for molecule in shifted.molecules:
        molecule.translate([0.5, 0, 0])
    other = board.session.register(shifted, structure_id="shifted")
    result = board.run(
        "compare_structures", ref, {"match": "unique_graph"}, target_ref=other
    )
    assert result["status"] == "indeterminate"
    assert "nonunique" in result["data"]["reason"]


def test_cli_and_live_rest_generate_same_frozen_cf0(example, tmp_path, capsys):
    from flask import Flask
    from mat_viewer.api import register_api
    from mat_viewer.app import ViewerBackend
    from mat_viewer.cli import main

    _, _, _, options, _, _ = example
    paths = {k: FIXTURES / f"scientific_cf0_{k}.cif" for k in ("parent", "replacement")}
    main(
        [
            "science",
            "apply_chemical_edit",
            str(paths["parent"]),
            "--target",
            str(paths["replacement"]),
            "--params-json",
            json.dumps(options),
            "--json",
        ]
    )
    off = json.loads(capsys.readouterr().out)
    folder = tmp_path / ".local"
    folder.mkdir()
    (folder / "catalog.local.json").write_text(
        json.dumps(
            {
                "structures": {
                    k: {"cif_path": str(v), "title": k} for k, v in paths.items()
                }
            }
        ),
        encoding="utf-8",
    )
    with ViewerBackend(
        preset_path=str(tmp_path / "preset.json"),
        root_dir=str(tmp_path),
        names=list(paths),
    ) as backend:
        server = Flask("cf0")
        register_api(type("Dash", (), {"server": server})(), backend)
        client = server.test_client()
        scenes = {
            scene["structure_name"]: scene["id"] for scene in backend.scene_store.list()
        }
        target = {
            "scene_id": scenes["parent"],
            "structure_id": "parent",
            "expected_revision": 1,
            "target_scene_id": scenes["replacement"],
            "target_structure_id": "replacement",
            "target_revision": 1,
        }
        prefix = "/api/v2/science"
        response = client.post(
            prefix + "/jobs",
            json={**target, "capability": "apply_chemical_edit", "parameters": options},
        )
        assert response.status_code == 202, response.get_json()
        job_url = prefix + "/jobs/" + response.get_json()["job_id"]
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            job = client.get(job_url).get_json()
            if job["status"] != "running":
                break
            time.sleep(0.02)
        assert job["status"] == "ready", job
        result = job["result"]
        assert result["data"] == off["data"]
        artifact_url = prefix + "/artifacts/" + result["artifact_id"]
        member = client.get(artifact_url + "/members/cf0/provenance.json")
        assert member.status_code == 200
        assert (
            json.loads(member.data)["result_hash"]
            == off["data"]["provenance"]["result_hash"]
        )
        preview = client.post(artifact_url + "/preview", json={"index": 0})
        assert preview.status_code == 200, preview.get_json()
        assert backend.effect_session().counters.commits == 0
        committed = client.post(
            "/api/v2/operate/commit",
            json={
                "candidate_id": preview.get_json()["candidate_id"],
                "scene_id": scenes["parent"],
                "expected_revision": 1,
            },
        )
        assert committed.status_code == 200, committed.get_json()
        assert committed.get_json()["output"]["revision"] == 2


def test_extreme_clash_radius_is_typed_before_upstream_allocates(example):
    board, source, target, args, _, _ = example
    args["placement"]["clash_scale"] = 1e80
    result = board.run("apply_chemical_edit", source, args, target_ref=target)
    assert result["status"] == "rejected"
    assert result["data"]["outcome"] == "RESOURCE_LIMIT"
    assert not result["structures"]


def test_periodic_translation_preserves_hbond_and_topology_under_a_changed_image(
    example,
):
    board, source, _, _, _, _ = example
    translated = board.session.checkout(source)
    translated.molecules[1].translate(translated.lattice[0])
    target = board.session.register(translated, structure_id="translated-image")
    pair = {site.site_id: site.site_id for site in board.session.snapshot(source).sites}
    report = board.run(
        "compare_structures", source, {"site_map": pair}, target_ref=target
    )["data"]
    assert max(d["distance_A"] for d in report["displacements"]) < 1e-12
    assert report["segments"] == []
    assert report["contacts"]["removed"] == report["contacts"]["added"] == []
    assert len(report["contacts"]["matched"]) == 1
    hbond = report["contacts"]["matched"][0]
    assert hbond["source"]["image"] == [1, 0, 0]
    assert hbond["target"]["image"] == [0, 0, 0]
    assert report["bonds"]["added"] == report["bonds"]["removed"] == []
